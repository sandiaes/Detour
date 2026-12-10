"""The aviationstack adapter (ADR 036, step 3 of the flight plan), against the fixtures.

``tests/fixtures/aviationstack/`` holds the documentation's example and variants built from it by
hand (each says so in its ``_note``): **no response was ever recorded** and no test reaches the
network. The client runs on a ``MockTransport``; the budget is a stub here and is tested against a
real database in ``test_flight_budget.py``.
"""

import copy
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine

from detour_api.adapters import aviationstack
from detour_api.adapters.aviationstack import (
    AviationstackClient,
    FlightBudgetExhausted,
    FlightStatus,
    ProviderUnavailable,
    choose_record,
    error_code,
    parse_flight_status,
    time_basis,
)
from detour_api.logging import configure_logging
from detour_api.settings import Settings

FIXTURES = Path(__file__).parent / "fixtures" / "aviationstack"
KEY = "k3y-SECRET-0123456789abcdef"
DAY = date(2019, 12, 12)
FETCHED = datetime(2019, 12, 12, 3, 0, tzinfo=UTC)


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text())
    return data


def parse(name: str, **kw: Any) -> FlightStatus | None:
    return parse_flight_status(load(name), "AA", "1004", DAY, fetched_at=FETCHED, **kw)


def only(name: str) -> FlightStatus:
    status = parse(name)
    assert status is not None
    return status


# -- the parser, case by case --------------------------------------------------------------------


def test_every_fixture_says_it_is_not_a_recording() -> None:
    for path in sorted(FIXTURES.glob("flights-*.json")):
        note = json.loads(path.read_text())["_note"]
        if path.name.endswith("-variant.json"):
            assert note.startswith("VARIANT, NOT A RECORDING"), path.name
        else:
            assert "Not a live recording" in note, path.name


def test_the_documented_active_flight() -> None:
    status = only("flights-documented.json")
    assert status.status == "active"
    assert status.departure.terminal == "2"
    assert status.departure.gate == "D11"
    assert status.departure.delay_minutes == 13
    # Times are kept as received: which clock they are on is the time basis, not this parser's call.
    assert status.departure.scheduled == "2019-12-12T04:20:00+00:00"
    assert status.departure.estimated == "2019-12-12T04:20:00+00:00"
    assert status.departure.actual == "2019-12-12T04:20:13+00:00"
    assert status.departure.timezone == "America/Los_Angeles"
    assert status.arrival.terminal == "A"
    assert status.arrival.gate == "A22"
    assert status.arrival.baggage == "A17"
    assert status.arrival.delay_minutes == 0
    assert status.arrival.actual is None  # not given: unknown, never filled in
    assert status.arrival.timezone == "America/Chicago"
    assert status.fetched_at == FETCHED
    assert status.source == "aviationstack"


def test_only_the_fields_of_decision_5_are_kept() -> None:
    dumped = json.dumps(only("flights-documented.json").model_dump(mode="json"))
    for dropped in (
        "N160AN",
        "A321",
        "American Airlines",
        "36.2856",
        "AAL1004",
        "KSFO",
        "San Fran",
    ):
        assert dropped not in dumped


def test_a_scheduled_flight_has_no_actual_time_and_no_delay() -> None:
    status = only("flights-scheduled-variant.json")
    assert status.status == "scheduled"
    assert status.departure.actual is None
    assert status.departure.delay_minutes is None
    assert status.departure.gate == "D11"
    assert status.arrival.delay_minutes is None


def test_a_landed_flight_carries_the_arrival_actual_time_and_belt() -> None:
    status = only("flights-landed-variant.json")
    assert status.status == "landed"
    assert status.arrival.actual == "2019-12-12T04:29:41+00:00"
    assert status.arrival.delay_minutes == 9
    assert status.arrival.baggage == "A17"


def test_a_cancelled_flight_has_no_estimate_gate_or_belt() -> None:
    status = only("flights-cancelled-variant.json")
    assert status.status == "cancelled"
    assert status.departure.estimated is None and status.departure.actual is None
    assert status.departure.gate is None and status.arrival.gate is None
    assert status.arrival.baggage is None
    assert status.departure.terminal == "2"  # what was given is still kept


def test_a_missing_gate_stays_none_and_nothing_is_invented() -> None:
    status = only("flights-missing-gate-variant.json")
    assert status.status == "scheduled"
    assert status.departure.terminal is None and status.departure.gate is None
    assert status.departure.estimated is None and status.departure.delay_minutes is None
    assert status.arrival.gate is None and status.arrival.baggage is None
    assert status.arrival.terminal == "A"
    assert status.arrival.estimated is None


def test_an_empty_answer_is_none_not_an_error() -> None:
    assert parse("flights-empty-variant.json") is None


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("scheduled", "scheduled"),
        ("active", "active"),
        ("landed", "landed"),
        ("cancelled", "cancelled"),
        ("incident", "incident"),
        ("diverted", "diverted"),
        ("delayed", "unknown"),  # not a provider value: the words never claim more than it gave
        ("", "unknown"),
        (None, "unknown"),
        (7, "unknown"),
    ],
)
def test_status_words_are_the_providers_six_or_unknown(given: Any, kept: str) -> None:
    payload = load("flights-documented.json")
    payload["data"][0]["flight_status"] = given
    status = parse_flight_status(payload, "AA", "1004", DAY, fetched_at=FETCHED)
    assert status is not None and status.status == kept


def test_a_missing_status_key_is_unknown() -> None:
    payload = load("flights-documented.json")
    del payload["data"][0]["flight_status"]
    status = parse_flight_status(payload, "AA", "1004", DAY, fetched_at=FETCHED)
    assert status is not None and status.status == "unknown"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("gate", "A-VERY-LONG-GATE-NAME"),  # the provider cuts these to 4 characters
        ("gate", "   "),
        ("gate", ["D11"]),
        ("gate", True),
        ("terminal", {"x": 1}),
        ("delay", "13"),
        ("delay", 13.5),
        ("delay", True),
        ("delay", 10**9),
        ("scheduled", "not a time"),
        ("scheduled", 123),
        ("estimated", "2019-13-45T00:00:00+00:00"),
        ("timezone", "Mars/Olympus"),
        ("timezone", 5),
    ],
)
def test_a_value_in_an_unexpected_shape_is_unknown_not_guessed(field: str, value: Any) -> None:
    payload = load("flights-documented.json")
    payload["data"][0]["departure"][field] = value
    status = parse_flight_status(payload, "AA", "1004", DAY, fetched_at=FETCHED)
    assert status is not None
    attribute = {"delay": "delay_minutes"}.get(field, field)
    assert getattr(status.departure, attribute) is None


def test_a_number_for_a_gate_is_read_as_its_digits_and_a_whole_float_delay_is_an_int() -> None:
    payload = load("flights-documented.json")
    payload["data"][0]["departure"]["gate"] = 12
    payload["data"][0]["departure"]["delay"] = 13.0
    payload["data"][0]["departure"]["delay"] = -4  # leaving early is a real value
    status = parse_flight_status(payload, "AA", "1004", DAY, fetched_at=FETCHED)
    assert status is not None
    assert status.departure.gate == "12" and status.departure.delay_minutes == -4


def test_blocks_of_the_wrong_type_give_unknowns() -> None:
    payload = load("flights-documented.json")
    payload["data"][0]["departure"] = "nothing"
    payload["data"][0]["arrival"] = None
    status = parse_flight_status(payload, "AA", "1004", DAY, fetched_at=FETCHED)
    assert status is not None
    assert status.departure.gate is None and status.arrival.baggage is None
    assert status.arrival.timezone is None


@pytest.mark.parametrize(
    "payload", [None, [], "x", {}, {"data": None}, {"data": "x"}, {"error": {}}]
)
def test_a_body_that_is_not_a_flights_answer_is_refused(payload: Any) -> None:
    with pytest.raises(ValueError, match="not a flights answer"):
        parse_flight_status(payload, "AA", "1004", DAY, fetched_at=FETCHED)


def test_records_that_are_not_objects_are_skipped() -> None:
    payload = load("flights-documented.json")
    payload["data"] = [None, "x", 3, *payload["data"]]
    assert parse_flight_status(payload, "AA", "1004", DAY, fetched_at=FETCHED) is not None


def test_the_snapshot_model_is_strict() -> None:
    status = only("flights-documented.json")
    with pytest.raises(ValidationError):
        FlightStatus(**{**status.model_dump(), "extra": 1})
    with pytest.raises(ValidationError):
        FlightStatus(**{**status.model_dump(), "fetched_at": datetime(2019, 1, 1)})  # no zone
    with pytest.raises(ValidationError):
        FlightStatus(**{**status.model_dump(), "status": "delayed"})
    with pytest.raises(ValidationError):
        status.departure.__setattr__("gate", "X")  # frozen


def test_a_snapshot_survives_a_json_round_trip() -> None:
    status = only("flights-landed-variant.json")
    assert FlightStatus.model_validate(json.loads(status.model_dump_json())) == status


# -- which record is the flight ------------------------------------------------------------------


def records(name: str = "flights-several-variant.json") -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = load(name)["data"]
    return data


def test_the_record_is_the_flight_on_the_legs_date() -> None:
    chosen = choose_record(records(), "AA1004", DAY, "SFO")
    assert chosen is not None
    assert chosen["flight_date"] == "2019-12-12"
    assert chosen["flight"]["iata"] == "AA1004"
    assert chosen["departure"]["iata"] == "SFO"
    assert choose_record(records(), "AA1004", date(2019, 12, 13), None) is not None
    assert choose_record(records(), "AA1004", date(2019, 12, 14), None) is None


def test_the_from_airport_narrows_the_match() -> None:
    oakland = choose_record(records(), "AA1004", DAY, "OAK")
    assert oakland is not None and oakland["departure"]["iata"] == "OAK"
    assert choose_record(records(), "AA1004", DAY, "SFO") is not None
    assert choose_record(records(), "AA1004", DAY, "LIS") is None


def test_a_codeshare_is_found_by_its_operating_number_but_the_real_flight_wins() -> None:
    both = records()
    chosen = choose_record(both, "AA1004", DAY, "SFO")
    assert chosen is not None and chosen["flight"].get("codeshared") is None
    only_codeshare = [r for r in both if r["flight"]["iata"] != "AA1004"]
    shared = choose_record(only_codeshare, "AA1004", DAY, None)
    assert shared is not None and shared["flight"]["iata"] == "BA7777"
    # ...and the marketing number finds its own record.
    own = choose_record(both, "BA7777", DAY, None)
    assert own is not None and own["flight"]["iata"] == "BA7777"


def test_the_choice_does_not_depend_on_the_order_of_the_answer() -> None:
    forward = records()
    backward = list(reversed(forward))
    for airport in ("SFO", "OAK", None):  # None: two airports tie, and the tie is broken the same
        assert choose_record(forward, "AA1004", DAY, airport) == choose_record(
            backward, "AA1004", DAY, airport
        )
    # Two codeshares of one flight: the first by flight.iata, in either order.
    a, b = copy.deepcopy(forward[3]), copy.deepcopy(forward[3])
    a["flight"]["iata"], b["flight"]["iata"] = "IB2000", "BA7777"
    first = choose_record([a, b], "AA1004", DAY, None)
    second = choose_record([b, a], "AA1004", DAY, None)
    assert first is not None and first == second
    assert first["flight"]["iata"] == "BA7777"


def test_a_different_flight_or_malformed_records_find_nothing() -> None:
    assert choose_record(records(), "AA9999", DAY, None) is None
    assert (
        choose_record([{"flight": None}, {}, {"flight": {"iata": 5}}], "AA1004", DAY, None) is None
    )
    assert choose_record([], "AA1004", DAY, None) is None


# -- which clock are the provider's times on -----------------------------------------------------


def test_the_time_basis_is_found_by_comparing_with_the_users_departure() -> None:
    # The user's flight leaves San Francisco at 04:20 local, which is 12:20 UTC.
    la = "America/Los_Angeles"
    leaves = time(4, 20)
    assert time_basis("2019-12-12T04:20:00+00:00", DAY, leaves, la) == "local"  # digits are local
    assert time_basis("2019-12-12T12:20:00+00:00", DAY, leaves, la) == "utc"
    assert time_basis("2019-12-12T12:20:00Z", DAY, leaves, la) == "utc"
    assert time_basis("2019-12-12T04:20:00-08:00", DAY, leaves, la) == "local"
    assert time_basis("2019-12-12T04:20:07+00:00", DAY, leaves, la) == "local"  # seconds ignored
    assert time_basis("2019-12-12T09:45:00+00:00", DAY, leaves, la) == "unknown"  # a changed time
    assert time_basis("2019-12-12T12:20:00", DAY, leaves, la) == "unknown"  # no offset, not local


def test_without_the_users_time_and_zone_the_basis_is_unknown() -> None:
    iso = "2019-12-12T04:20:00+00:00"
    la = "America/Los_Angeles"
    assert time_basis(None, DAY, time(4, 20), la) == "unknown"
    assert time_basis(iso, None, time(4, 20), la) == "unknown"
    assert time_basis(iso, DAY, None, la) == "unknown"
    assert time_basis(iso, DAY, time(4, 20), None) == "unknown"
    assert time_basis(iso, DAY, time(4, 20), "Mars/Olympus") == "unknown"


def test_the_snapshot_carries_the_basis_when_the_leg_is_given() -> None:
    kw = {"departure_time": time(4, 20), "departure_tz": "America/Los_Angeles"}
    assert parse("flights-documented.json", **kw).time_basis == "local"  # type: ignore[union-attr]
    assert only("flights-documented.json").time_basis == "unknown"
    utc = parse(
        "flights-documented.json", departure_time=time(20, 20), departure_tz="America/Los_Angeles"
    )
    assert utc is not None and utc.time_basis == "unknown"


# -- error bodies ---------------------------------------------------------------------------------


def test_error_codes_come_from_the_documented_bodies_and_a_route_is_not_a_code() -> None:
    examples = load("errors-documented.json")["examples"]
    assert error_code(examples["401 invalid_access_key"]) == "invalid_access_key"
    assert error_code(examples["429 usage_limit_reached"]) == "usage_limit_reached"
    assert error_code(examples["405 method_not_allowed"]) is None  # its code is a route
    assert error_code(None) is None and error_code({"error": "x"}) is None
    assert error_code({"error": {"code": 5}}) is None


# -- the client -----------------------------------------------------------------------------------


class Clock:
    """A monotonic clock and a wall clock the test moves by hand: the client never sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Reservations:
    """Stands in for ``reserve_call_window`` (tested on a real database elsewhere)."""

    def __init__(self) -> None:
        self.caps: list[int] = []
        self.daily: list[int] = []
        self.allow = True
        self.broken = False

    def __call__(self, engine: Any, provider: str, *, window_cap: int, daily_budget: int) -> bool:
        assert provider == "aviationstack"
        if self.broken:
            from sqlalchemy.exc import OperationalError

            raise OperationalError("SELECT", {}, Exception("secret detail"))
        self.caps.append(window_cap)
        self.daily.append(daily_budget)
        return self.allow


class Rig:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, **settings: Any) -> None:
        self.requests: list[httpx.Request] = []
        self.responder: Callable[[httpx.Request], httpx.Response] = lambda r: httpx.Response(
            200, json=load("flights-documented.json")
        )
        self.clock = Clock()
        self.reservations = Reservations()
        monkeypatch.setattr(aviationstack, "reserve_call_window", self.reservations)
        self.settings = Settings(
            environment="test",
            aviationstack_key=KEY,
            aviationstack_min_interval_seconds=60,
            **settings,
        )
        self.client = AviationstackClient(
            self.settings,
            create_engine("postgresql+psycopg://x@localhost/none"),
            httpx.MockTransport(self._handle),
            now=self.clock,
            utcnow=lambda: FETCHED,
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responder(request)

    def respond(self, status: int, body: Any, **headers: str) -> None:
        self.responder = lambda r: httpx.Response(status, json=body, headers=headers)

    def later(self, seconds: float) -> None:
        self.clock.now += seconds

    def ask(self, **kw: Any) -> FlightStatus | None:
        return self.client.flight_status("aa", "1004", DAY, **kw)


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(monkeypatch)


def test_a_call_sends_only_the_flight_code_and_the_departure_airport(rig: Rig) -> None:
    status = rig.ask(from_airport="sfo")
    assert status is not None and status.status == "active"
    assert status.fetched_at == FETCHED
    (request,) = rig.requests
    assert request.method == "GET"
    assert request.url.scheme == "https" and request.url.host == "api.aviationstack.com"
    assert request.url.path == "/v1/flights"
    assert dict(request.url.params) == {
        "access_key": KEY,
        "flight_iata": "AA1004",
        "dep_iata": "SFO",
    }  # no flight_date (a Basic feature, ADR 036 decision 3), no name, no trip
    assert request.headers["User-Agent"].startswith("Detour-backend/")
    assert request.extensions["timeout"]["read"] == 8.0


def test_without_a_from_airport_dep_iata_is_not_sent(rig: Rig) -> None:
    rig.ask()
    assert "dep_iata" not in rig.requests[0].url.params


def test_the_leg_lets_the_parser_tell_the_clock(rig: Rig) -> None:
    status = rig.ask(departure_time=time(4, 20), departure_tz="America/Los_Angeles")
    assert status is not None and status.time_basis == "local"


def test_a_flight_the_provider_does_not_have_is_none_and_still_counts(rig: Rig) -> None:
    rig.respond(200, load("flights-empty-variant.json"))
    assert rig.ask() is None
    assert len(rig.requests) == 1 and rig.reservations.caps == [95]


def test_the_budget_is_reserved_before_the_call_and_refresh_may_use_the_reserve(rig: Rig) -> None:
    rig.ask()
    rig.later(61)
    rig.ask(refresh=True)
    assert rig.reservations.caps == [95, 100]
    assert rig.reservations.daily == [20, 20]


def test_a_spent_budget_makes_no_call(rig: Rig) -> None:
    rig.reservations.allow = False
    with pytest.raises(FlightBudgetExhausted) as info:
        rig.ask()
    assert info.value.reason == "budget"
    assert rig.requests == []
    # It did not use the politeness interval either: the next question may go at once.
    rig.reservations.allow = True
    assert rig.ask() is not None


def test_an_unreadable_budget_makes_no_call(rig: Rig) -> None:
    rig.reservations.broken = True
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert info.value.reason == "database" and rig.requests == []
    assert "secret detail" not in repr(info.value) and info.value.__cause__ is None


def test_calls_are_at_least_a_minute_apart_and_a_refused_one_costs_nothing(rig: Rig) -> None:
    rig.ask()
    rig.later(59)
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert info.value.reason == "paced" and info.value.retry_after == pytest.approx(1.0)
    assert len(rig.requests) == 1 and rig.reservations.caps == [95]
    rig.later(1)
    assert rig.ask() is not None
    assert len(rig.requests) == 2


def test_only_one_call_is_in_flight(rig: Rig) -> None:
    def reenter(_: httpx.Request) -> httpx.Response:
        with pytest.raises(ProviderUnavailable) as info:
            rig.ask()
        assert info.value.reason == "busy"
        return httpx.Response(200, json=load("flights-documented.json"))

    rig.responder = reenter
    assert rig.ask() is not None
    assert len(rig.requests) == 1


ERRORS = load("errors-documented.json")["examples"]


@pytest.mark.parametrize(
    "name",
    ["429 usage_limit_reached", "429 daily_usage_limit_reached", "429 fair_use_limit_reached"],
)
def test_a_quota_error_stops_calls_for_24_hours(rig: Rig, name: str) -> None:
    rig.respond(429, ERRORS[name])
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert info.value.reason == "quota" and info.value.retry_after == 24 * 3600
    rig.later(3600)
    with pytest.raises(ProviderUnavailable) as again:
        rig.ask()
    assert again.value.reason == "quota"
    assert len(rig.requests) == 1
    rig.later(24 * 3600)
    rig.respond(200, load("flights-documented.json"))
    assert rig.ask() is not None


@pytest.mark.parametrize(
    "name",
    [
        "401 invalid_access_key",
        "401 missing_access_key",
        "401 inactive_user",
        "401 account_on_hold",
        "403 function_access_restricted",
        "403 https_access_restricted",
        "403 api_access_blocked",
    ],
)
def test_a_credential_or_plan_error_stops_until_restart(rig: Rig, name: str) -> None:
    status, code = name.split(" ")
    rig.respond(int(status), ERRORS[name])
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert (info.value.reason, info.value.code) == ("stopped", code)
    rig.later(10 * 24 * 3600)
    with pytest.raises(ProviderUnavailable) as again:
        rig.ask()
    assert (again.value.reason, again.value.code) == ("stopped", code)
    assert len(rig.requests) == 1  # no retry can help


def test_a_rate_limit_waits_for_retry_after_or_five_minutes(rig: Rig) -> None:
    rig.respond(429, ERRORS["429 rate_limit_reached"], **{"Retry-After": "120"})
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert (info.value.reason, info.value.retry_after) == ("rate_limited", 120.0)
    # The breaker is open for the longer of its own pause (5 minutes) and Retry-After.
    rig.later(299)
    with pytest.raises(ProviderUnavailable) as paused:
        rig.ask()
    assert paused.value.reason == "paused" and len(rig.requests) == 1
    rig.later(2)
    rig.respond(200, load("flights-documented.json"))
    assert rig.ask() is not None  # the probe succeeds and closes it


def test_a_bare_429_without_a_body_is_a_rate_limit(rig: Rig) -> None:
    rig.responder = lambda r: httpx.Response(429, content=b"slow down")
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert (info.value.reason, info.value.retry_after) == ("rate_limited", 300.0)


@pytest.mark.parametrize(
    "name",
    ["500 internal_error", "503 maintenance_mode", "400 validation_error", "404 404_not_found"],
)
def test_other_errors_open_the_circuit_breaker(rig: Rig, name: str) -> None:
    status = int(name.split(" ")[0])
    rig.respond(status, ERRORS[name])
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert info.value.reason == "http_error"
    rig.later(61)  # the breaker's first pause is 60 s
    rig.respond(200, load("flights-documented.json"))
    assert rig.ask() is not None  # half-open: one probe, and it succeeded
    assert len(rig.requests) == 2


def test_an_error_inside_a_200_answer_is_still_an_error(rig: Rig) -> None:
    rig.respond(200, ERRORS["429 usage_limit_reached"])
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert info.value.reason == "quota"


def test_a_failure_pauses_calls_and_one_probe_follows(rig: Rig) -> None:
    rig.respond(500, ERRORS["500 internal_error"])
    with pytest.raises(ProviderUnavailable):
        rig.ask()
    rig.later(61)
    with pytest.raises(ProviderUnavailable) as second:
        rig.ask()  # the probe fails: the pause doubles to 120 s
    assert second.value.reason == "http_error"
    rig.later(61)
    with pytest.raises(ProviderUnavailable) as third:
        rig.ask()
    assert third.value.reason == "paused"
    assert len(rig.requests) == 2


@pytest.mark.parametrize(
    ("fail", "reason"),
    [
        (httpx.ReadTimeout("timed out"), "timeout"),
        (httpx.ConnectError("refused"), "network"),
    ],
)
def test_a_timeout_or_a_dead_network_is_unavailable(rig: Rig, fail: Exception, reason: str) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        # Like httpx's own errors when they are asked to show the request: the URL is in the text.
        if isinstance(fail, httpx.ReadTimeout):
            raise httpx.ReadTimeout(f"{fail} for {request.url}", request=request)
        raise httpx.ConnectError(f"{fail} for {request.url}", request=request)

    rig.responder = boom
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert info.value.reason == reason
    assert KEY not in str(info.value) and KEY not in repr(info.value)


@pytest.mark.parametrize("body", [b"<html>nope</html>", b"[]", b'"x"', b'{"data": 5}'])
def test_an_answer_that_is_not_flights_is_unavailable_and_opens_the_breaker(
    rig: Rig, body: bytes
) -> None:
    rig.responder = lambda r: httpx.Response(200, content=body)
    with pytest.raises(ProviderUnavailable) as info:
        rig.ask()
    assert info.value.reason == "bad_response"
    rig.later(61)
    with pytest.raises(ProviderUnavailable) as again:
        rig.ask()  # the probe is allowed after the pause (and fails the same way)
    assert again.value.reason == "bad_response" and len(rig.requests) == 2


def test_a_record_the_strict_model_refuses_is_unavailable_not_a_crash(rig: Rig) -> None:
    payload = load("flights-documented.json")
    payload["data"][0]["departure"]["gate"] = "D11"
    payload["data"][0]["flight_status"] = ["active"]
    rig.respond(200, payload)
    status = rig.ask()
    assert status is not None and status.status == "unknown"


def test_the_feature_is_off_without_a_key_a_flag_or_in_tests_without_a_transport() -> None:
    engine = create_engine("postgresql+psycopg://x@localhost/none")
    keyless = AviationstackClient(
        Settings(environment="test"), engine, httpx.MockTransport(lambda r: httpx.Response(500))
    )
    assert keyless.enabled is False
    with pytest.raises(ProviderUnavailable) as info:
        keyless.flight_status("AA", "1004", DAY)
    assert info.value.reason == "disabled"
    keyed = Settings(environment="test", aviationstack_key=KEY)
    assert AviationstackClient(keyed, engine).enabled is False  # tests never reach the network
    assert (
        AviationstackClient(keyed, None, httpx.MockTransport(lambda r: httpx.Response(500))).enabled
        is False
    )
    off = Settings(environment="test", aviationstack_key=KEY, aviationstack_enabled=False)
    assert (
        AviationstackClient(off, engine, httpx.MockTransport(lambda r: httpx.Response(500))).enabled
        is False
    )
    assert (
        AviationstackClient(
            keyed, engine, httpx.MockTransport(lambda r: httpx.Response(500))
        ).enabled
        is True
    )


@pytest.mark.parametrize(
    ("carrier", "number", "airport"),
    [
        ("A", "1004", None),
        ("AAA", "1004", None),
        ("AA", "", None),
        ("AA", "12345", None),
        ("AA", "10 4", None),
        ("AA", "1004", "SF"),
        ("AA", "1004", "S1O"),
    ],
)
def test_a_malformed_flight_is_refused_before_anything_happens(
    rig: Rig, carrier: str, number: str, airport: str | None
) -> None:
    with pytest.raises(ValueError, match="not a"):
        rig.client.flight_status(carrier, number, DAY, from_airport=airport)
    assert rig.requests == [] and rig.reservations.caps == []


def test_a_flight_number_with_a_letter_and_digit_carrier_is_accepted(rig: Rig) -> None:
    rig.client.flight_status("u2", "86a", DAY)
    assert rig.requests[0].url.params["flight_iata"] == "U286A"


# -- settings -------------------------------------------------------------------------------------


def test_settings_defaults_follow_the_adr() -> None:
    s = Settings(environment="test")
    assert s.aviationstack_key is None and s.aviationstack_enabled is True
    assert s.aviationstack_base_url == "https://api.aviationstack.com/v1"
    assert (s.aviationstack_timeout_seconds, s.aviationstack_min_interval_seconds) == (8.0, 60.0)
    assert (s.aviationstack_monthly_budget, s.aviationstack_refresh_reserve) == (95, 5)
    assert s.aviationstack_daily_budget == 20
    assert s.aviationstack_user_agent.startswith("Detour-backend/")


def test_the_key_is_a_secret_and_the_url_must_be_https(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DETOUR_AVIATIONSTACK_KEY", KEY)
    s = Settings(environment="test")
    assert s.aviationstack_key is not None and s.aviationstack_key.get_secret_value() == KEY
    assert KEY not in repr(s) and KEY not in str(s) and KEY not in s.model_dump_json()
    with pytest.raises(ValidationError, match="must use https"):
        Settings(aviationstack_base_url="http://api.aviationstack.com/v1")
    assert (
        Settings(aviationstack_base_url="https://example.org/v1/").aviationstack_base_url
        == "https://example.org/v1"
    )


# -- the key never reaches a log line -------------------------------------------------------------


def test_the_key_never_appears_in_a_log_line_or_an_exception(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging("DEBUG")
    rig = Rig(monkeypatch)
    seen: list[str] = []

    def attempt() -> None:
        try:
            rig.ask(from_airport="SFO")
        except ProviderUnavailable as exc:
            seen.append(f"{exc!s} {exc!r} {exc.__cause__!r} {exc.__context__!r}")

    for status, body in (
        (500, ERRORS["500 internal_error"]),
        (429, ERRORS["429 rate_limit_reached"]),
        (401, ERRORS["401 invalid_access_key"]),
        (200, {"data": 5}),
    ):
        rig = Rig(monkeypatch)  # a fresh breaker for each failure
        rig.respond(status, body)
        attempt()

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    rig = Rig(monkeypatch)
    rig.responder = refused
    attempt()
    out = capsys.readouterr().out
    assert out and "aviationstack" in out  # the failures were logged...
    assert (
        KEY not in out and KEY not in " ".join(seen) and KEY not in caplog.text
    )  # ...without the key
    assert "access_key=" not in out  # (an error code may say invalid_access_key)
