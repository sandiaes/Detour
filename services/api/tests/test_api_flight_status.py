"""Flight status on read (ADR 036, step 4): the cached snapshot at once, "Refresh now" once.

No call reaches aviationstack: the provider is a ``MockTransport`` serving a record built from the
documentation's example (see ``tests/fixtures/aviationstack/README.md``: nothing here is a
recording). The clock is a fake one, so the six hours around a departure and the fifteen minutes of
a fresh answer are exact, and the budget lives in a real database.
"""

import copy
import json
import threading
import time as real_time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine

from detour_api.adapters.aviationstack import AviationstackClient
from detour_api.adapters.budget import _allowed_from, window_resume_date
from detour_api.flights import service as flight_service
from detour_api.flights import status_cache
from detour_api.images.store import MemoryImageStore
from detour_api.main import create_app
from detour_api.settings import Settings
from tests.conftest import TEST_SECRET, ApiEnv
from tests.test_api_flights import FLIGHT, START, _fly
from tests.test_api_optimize import _trip
from tests.test_api_trips import add_item, sql

pytestmark = pytest.mark.db

FIXTURES = Path(__file__).parent / "fixtures" / "aviationstack"
KEY = "test-key-0123456789abcdef"
# The leg of tests.test_api_flights: TP 1234, LIS -> FCO, 10:05 Lisbon time on START (UTC in
# January), 170 minutes long, so it lands at 12:55 UTC.
DEPARTURE = datetime(2027, 1, 15, 10, 5, tzinfo=UTC)
ARRIVAL = datetime(2027, 1, 15, 12, 55, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@dataclass
class Provider:
    """aviationstack, as far as these tests go: the answer is the documentation's example turned
    into TP 1234 leaving Lisbon on the leg's date."""

    requests: list[httpx.Request] = field(default_factory=list)
    mode: str = "ok"
    status: str = "scheduled"
    gate: str | None = "D11"
    delay: int | None = 35
    pause: float = 0.0  # seconds a call takes, for the two-phones test

    def record(self) -> dict[str, Any]:
        doc = json.loads((FIXTURES / "flights-scheduled-variant.json").read_text())
        record: dict[str, Any] = copy.deepcopy(doc["data"][0])
        record["flight_date"] = START
        record["flight_status"] = self.status
        record["flight"] = {"number": "1234", "iata": "TP1234", "icao": "TAP1234"}
        record["departure"].update(
            iata="LIS",
            timezone="Europe/Lisbon",
            gate=self.gate,
            delay=self.delay,
            scheduled=f"{START}T10:05:00+00:00",
            estimated=f"{START}T10:40:00+00:00",
        )
        record["arrival"].update(iata="FCO", timezone="Europe/Rome")
        return record

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.pause:
            real_time.sleep(self.pause)
        if self.mode == "timeout":
            raise httpx.ConnectTimeout("simulated", request=request)
        if self.mode in ("quota", "bad_key"):
            code = "usage_limit_reached" if self.mode == "quota" else "invalid_access_key"
            status = 429 if self.mode == "quota" else 401
            return httpx.Response(status, json={"error": {"code": code, "message": "x"}})
        if self.mode == "500":
            return httpx.Response(500, json={"error": {"code": "internal", "message": "x"}})
        data = [] if self.mode == "empty" else [self.record()]
        return httpx.Response(200, json={"pagination": {"count": len(data)}, "data": data})


@dataclass
class StatusEnv:
    env: ApiEnv
    client: TestClient
    provider: Provider
    clock: Clock

    @property
    def headers(self) -> dict[str, str]:
        return self.env.headers

    def url(self, trip: dict[str, Any], leg: dict[str, Any], suffix: str = "") -> str:
        return f"/v1/trips/{trip['id']}/flights/{leg['id']}/status{suffix}"

    def read(
        self, trip: dict[str, Any], leg: dict[str, Any], headers: dict[str, str] | None = None
    ) -> httpx.Response:
        response: httpx.Response = self.client.get(
            self.url(trip, leg), headers=headers or self.headers
        )
        return response

    def refresh(
        self, trip: dict[str, Any], leg: dict[str, Any], headers: dict[str, str] | None = None
    ) -> httpx.Response:
        response: httpx.Response = self.client.post(
            self.url(trip, leg, "/refresh"), headers=headers or self.headers
        )
        return response

    def spend(self, rows: list[tuple[int, int]]) -> None:
        """Calls already made: (days ago, calls)."""
        for ago, calls in rows:
            sql(
                self.env,
                "INSERT INTO app.provider_usage (provider, usage_date, calls)"
                " VALUES ('aviationstack', (now() AT TIME ZONE 'UTC')::date - %s, %s)",
                ago,
                calls,
            )

    def used(self) -> int:
        return int(
            sql(
                self.env,
                "SELECT COALESCE(sum(calls), 0) FROM app.provider_usage"
                " WHERE provider = 'aviationstack'",
            )[0][0]
        )


def _status_app(
    env: ApiEnv, provider: Provider, clock: Clock, *, key: str | None, **extra: Any
) -> Iterator[TestClient]:
    settings = Settings(
        environment="test",
        token_secret=TEST_SECRET,
        database_url=env.database_url,
        rate_limit_enabled=False,
        aviationstack_key=None if key is None else SecretStr(key),
        aviationstack_min_interval_seconds=0,
        **extra,
    )
    app = create_app(
        settings,
        aviationstack_transport=httpx.MockTransport(provider),
        clock=clock,
        file_store=MemoryImageStore(),
    )
    with TestClient(app) as client:
        yield client


@pytest.fixture
def fs(api_env: ApiEnv) -> Iterator[StatusEnv]:
    """The API with the provider switched on (a key and a mock transport), an hour before TP 1234
    leaves."""
    provider, clock = Provider(), Clock(DEPARTURE - timedelta(hours=1))
    for client in _status_app(api_env, provider, clock, key=KEY):
        yield StatusEnv(api_env, client, provider, clock)


def _flight(env: ApiEnv, **transport: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """A dated trip with TP 1234 on day 1: the trip and the leg."""
    trip, plan = _trip(env, start_date=START)
    r = _fly(env, plan, start_time="10:05:00", duration_minutes=170, transport=transport)
    assert r.status_code == 201, r.text
    return trip, r.json()


# -- reading --------------------------------------------------------------------------------------


def test_a_read_answers_from_the_cache_and_never_calls_the_provider(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    r = fs.read(trip, leg)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["item_id"] == leg["id"]
    assert (body["state"], body["snapshot"], body["fetched_at"]) == ("not_fetched", None, None)
    assert body["source"] == "aviationstack" and body["stale"] is False
    # An hour before departure, never asked, budget unspent, a key set: Refresh would be made.
    assert body["refreshable"] is True
    assert body["budget_exhausted_until"] is None and body["provider_problem"] is None
    assert fs.provider.requests == []
    # The same after a refresh: reading again still makes no call.
    assert fs.refresh(trip, leg).status_code == 200
    assert len(fs.provider.requests) == 1
    for _ in range(3):
        assert fs.read(trip, leg).status_code == 200
    assert len(fs.provider.requests) == 1


def test_reading_the_trip_or_its_plan_never_calls_the_provider(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    fs.provider.pause = 5.0  # a call would make these reads crawl: none is made
    started = real_time.monotonic()
    plan_id = fs.env.client.get(f"/v1/trips/{trip['id']}/itineraries", headers=fs.headers).json()[0]
    for url in (
        f"/v1/trips/{trip['id']}",
        "/v1/trips",
        f"/v1/itineraries/{plan_id['id']}",
        f"/v1/trips/{trip['id']}/itineraries",
    ):
        assert fs.client.get(url, headers=fs.headers).status_code == 200, url
    assert fs.provider.requests == []
    assert real_time.monotonic() - started < 4
    del leg


def test_a_refresh_asks_once_and_the_snapshot_is_what_the_provider_said(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    r = fs.refresh(trip, leg)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "found" and body["source"] == "aviationstack"
    snap = body["snapshot"]
    assert snap["status"] == "scheduled" and snap["source"] == "aviationstack"
    assert snap["departure"]["gate"] == "D11" and snap["departure"]["terminal"] == "2"
    assert snap["departure"]["delay_minutes"] == 35
    assert snap["arrival"]["baggage"] == "A17"
    assert snap["time_basis"] == "local"  # the provider's 10:05 is the leg's own 10:05
    assert body["fetched_at"] == snap["fetched_at"] == "2027-01-15T09:05:00Z"
    assert body["refreshable"] is False  # fresh: younger than 15 minutes
    # What leaves the server: the flight code and the departure airport. Never a date.
    (request,) = fs.provider.requests
    assert dict(request.url.params) == {
        "access_key": KEY,
        "flight_iata": "TP1234",
        "dep_iata": "LIS",
    }
    assert request.headers["user-agent"].startswith("Detour-backend")
    assert KEY not in r.text
    # A reader sees the same, and the call was counted before it was made.
    assert fs.read(trip, leg).json() == body
    assert fs.used() == 1


def test_the_cache_row_is_kept_until_a_week_after_the_arrival(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    assert fs.refresh(trip, leg).status_code == 200
    rows = sql(
        fs.env,
        "SELECT carrier, number, departure_date, result, retain_until, next_check_at"
        " FROM app.flight_status",
    )
    # Fetched an hour before departure, the answer says the flight leaves at 10:40 (35 minutes
    # late), so the checks move with it: the next is 90 minutes before 10:40 (ADR 036 decision 8).
    next_check = DEPARTURE + timedelta(minutes=35) - timedelta(minutes=90)
    assert rows == [
        ("TP", "1234", date(2027, 1, 15), "found", ARRIVAL + timedelta(days=7), next_check)
    ]


def test_a_flight_the_provider_does_not_have_yet_is_remembered_as_such(fs: StatusEnv) -> None:
    fs.provider.mode = "empty"
    trip, leg = _flight(fs.env)
    r = fs.refresh(trip, leg)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "not_yet_available" and body["snapshot"] is None
    assert body["fetched_at"] == "2027-01-15T09:05:00Z"  # asked, and it had nothing
    assert fs.used() == 1  # an empty answer counts as a call (ADR 036, decision 4)
    assert fs.read(trip, leg).json()["state"] == "not_yet_available"


# -- when a refresh is allowed -------------------------------------------------------------------


def test_a_fresh_answer_is_returned_without_a_second_call_and_ages_after_15_minutes(
    fs: StatusEnv,
) -> None:
    trip, leg = _flight(fs.env)
    first = fs.refresh(trip, leg).json()
    fs.clock.advance(minutes=15)  # exactly 15 minutes is still fresh: "older than 15 min"
    again = fs.refresh(trip, leg)
    assert again.status_code == 200 and again.json() == first
    assert len(fs.provider.requests) == 1
    assert fs.read(trip, leg).json()["refreshable"] is False
    fs.clock.advance(seconds=1)
    assert fs.read(trip, leg).json()["refreshable"] is True
    fs.provider.delay = 50
    second = fs.refresh(trip, leg).json()
    assert len(fs.provider.requests) == 2
    assert second["snapshot"]["departure"]["delay_minutes"] == 50
    assert second["fetched_at"] == "2027-01-15T09:20:01Z"


def test_a_refresh_is_for_the_six_hours_around_the_departure(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    for at, allowed, reason in [
        (DEPARTURE - timedelta(hours=6, minutes=1), False, "too_early"),
        (DEPARTURE - timedelta(hours=6), True, None),
        (DEPARTURE + timedelta(hours=6), True, None),
        (DEPARTURE + timedelta(hours=6, minutes=1), False, "too_late"),
    ]:
        fs.clock.now = at
        sql(fs.env, "DELETE FROM app.flight_status")  # no cache: only the time decides
        assert fs.read(trip, leg).json()["refreshable"] is allowed, at
        r = fs.refresh(trip, leg)
        if allowed:
            assert r.status_code == 200, r.text
        else:
            assert r.status_code == 409 and r.json()["code"] == "refresh_not_allowed"
            assert r.json()["reason"] == reason


def test_a_leg_without_a_start_time_cannot_be_refreshed_but_can_be_read(fs: StatusEnv) -> None:
    _, plan = _trip(fs.env, start_date=START)
    trip = fs.env.client.get("/v1/trips", headers=fs.headers).json()[0]
    leg = _fly(fs.env, plan).json()  # no start time, so no departure instant
    assert leg["start_time"] is None
    r = fs.read(trip, leg)
    assert r.status_code == 200 and r.json()["refreshable"] is False
    refused = fs.refresh(trip, leg)
    assert refused.status_code == 409 and refused.json()["reason"] == "no_departure"
    assert fs.provider.requests == []


# -- what has a status ---------------------------------------------------------------------------


def test_only_a_flight_with_its_code_number_and_a_dated_day_has_a_status(fs: StatusEnv) -> None:
    trip, plan = _trip(fs.env, start_date=START)
    no_number = _fly(fs.env, plan, transport={"flight": {"carrier": "TP"}}).json()
    no_carrier = _fly(fs.env, plan, transport={"flight": {"from_airport": "LIS"}}).json()
    for leg in (no_number, no_carrier):
        r = fs.read(trip, leg)
        assert r.status_code == 422 and r.json()["code"] == "flight_incomplete"
        assert fs.refresh(trip, leg).status_code == 422
    # A trip without dates has days without dates: the flight has no departure date.
    undated, undated_plan = _trip(fs.env)
    leg = _fly(fs.env, undated_plan, start_time="10:05:00", duration_minutes=170).json()
    r = fs.read(undated, leg)
    assert r.status_code == 422 and r.json()["code"] == "flight_incomplete"
    assert fs.provider.requests == []


def test_a_leg_that_is_not_a_flight_of_this_trip_is_not_found(fs: StatusEnv) -> None:
    trip, plan = _trip(fs.env, start_date=START)
    train = add_item(
        fs.env,
        plan,
        1,
        type="transport",
        transport={"mode": "train", "from_name": "Vienna", "to_name": "Graz"},
        start_time="09:00:00",
        duration_minutes=150,
    ).json()
    _, other_plan = _trip(fs.env, start_date=START)
    flight = _fly(fs.env, other_plan, start_time="10:05:00", duration_minutes=170).json()
    for item in (train["id"], flight["id"], str(uuid.uuid4())):
        for method in (fs.client.get, fs.client.post):
            suffix = "/status" if method == fs.client.get else "/status/refresh"
            r = method(f"/v1/trips/{trip['id']}/flights/{item}{suffix}", headers=fs.headers)
            assert r.status_code == 404, (item, r.text)
    assert fs.provider.requests == []


def test_only_members_of_the_trip_can_read_or_refresh(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    stranger = fs.env.other_installation()
    assert fs.read(trip, leg, stranger).status_code == 404
    assert fs.refresh(trip, leg, stranger).status_code == 404
    assert fs.client.get(fs.url(trip, leg)).status_code == 401  # no token at all
    assert fs.provider.requests == []
    # A partner on the trip gets what the owner's refresh fetched: one flight, one call.
    partner = fs.env.other_installation()
    person = fs.client.get("/v1/me", headers=partner).json()["person_id"]
    sql(
        fs.env,
        "INSERT INTO app.trip_member (trip_id, person_id, role, added_by)"
        " VALUES (%s, %s, 'editor', %s)",
        trip["id"],
        person,
        str(fs.env.installation_id),
    )
    owners = fs.refresh(trip, leg).json()
    assert fs.read(trip, leg, partner).json() == owners
    assert fs.refresh(trip, leg, partner).json() == owners
    assert len(fs.provider.requests) == 1


def test_with_a_people_list_a_strangers_flight_reads_as_not_set_up(api_env: ApiEnv) -> None:
    """Step 7 review: with DETOUR_FLIGHT_STATUS_PERSON_IDS only the listed people's trips use the
    provider. A stranger holding the owner's flight can neither spend a call, nor read the shared
    cache (which would tell them someone here is on that flight), nor steer it with their leg."""
    provider, clock = Provider(), Clock(DEPARTURE - timedelta(hours=1))
    stranger_env = replace(api_env, headers=api_env.other_installation())
    trip, leg = _flight(api_env)
    their_trip, their_leg = _flight(
        stranger_env, flight={**FLIGHT["flight"], "from_airport": "OPO"}
    )
    people = str(api_env.installation_id)  # a person's id is its first phone's id
    for client in _status_app(
        api_env, provider, clock, key=KEY, flight_status_person_ids=f"x, {people}"
    ):
        fs = StatusEnv(api_env, client, provider, clock)
        stranger = stranger_env.headers
        refused = fs.refresh(their_trip, their_leg, stranger)
        assert refused.status_code == 503, refused.text
        assert refused.json()["code"] == "flight_status_unavailable"
        assert refused.json()["reason"] == "not_set_up"
        assert provider.requests == [] and fs.used() == 0
        # The owner's refresh asks for the owner's flight from the owner's airport.
        assert fs.refresh(trip, leg).json()["state"] == "found"
        (request,) = provider.requests
        assert request.url.params["dep_iata"] == "LIS"
        # The stranger's copy still reads as never asked: nothing of the cache is shown.
        body = fs.read(their_trip, their_leg, stranger).json()
        assert (body["state"], body["snapshot"], body["fetched_at"]) == ("not_fetched", None, None)
        assert body["provider_problem"] == "not_set_up" and body["refreshable"] is False
        assert body["budget_exhausted_until"] is None
        assert fs.read(trip, leg).json()["state"] == "found"
        # A partner on the owner's trip is covered by the owner's membership.
        partner = api_env.other_installation()
        person = fs.client.get("/v1/me", headers=partner).json()["person_id"]
        sql(
            api_env,
            "INSERT INTO app.trip_member (trip_id, person_id, role, added_by)"
            " VALUES (%s, %s, 'editor', %s)",
            trip["id"],
            person,
            people,
        )
        assert fs.read(trip, leg, partner).json()["state"] == "found"
    assert len(provider.requests) == 1


def test_without_a_people_list_every_trip_uses_flight_status(fs: StatusEnv) -> None:
    """The list is empty by default: every member's trip may refresh, as before the review."""
    stranger_env = replace(fs.env, headers=fs.env.other_installation())
    their_trip, their_leg = _flight(stranger_env)
    assert fs.refresh(their_trip, their_leg, stranger_env.headers).status_code == 200
    assert len(fs.provider.requests) == 1


def test_two_phones_pressing_refresh_together_cause_one_call(fs: StatusEnv) -> None:
    """The advisory lock of the flight: the second phone waits for the first one's call and then
    finds its fresh answer."""
    trip, leg = _flight(fs.env)
    fs.provider.pause = 0.6
    engine = create_engine(fs.env.database_url.replace("postgresql://", "postgresql+psycopg://", 1))
    settings = Settings(
        environment="test",
        token_secret=TEST_SECRET,
        database_url=fs.env.database_url,
        aviationstack_key=SecretStr(KEY),
        aviationstack_min_interval_seconds=0,
    )
    client = AviationstackClient(
        settings, engine, httpx.MockTransport(fs.provider), utcnow=fs.clock
    )
    with engine.begin() as conn:
        found = flight_service.load_leg(
            conn, fs.env.installation_id, uuid.UUID(trip["id"]), uuid.UUID(leg["id"])
        )
    results: list[Any] = []

    def phone() -> None:
        try:
            results.append(flight_service.refresh_status(engine, settings, client, found, fs.clock))
        except Exception as exc:  # the assertions below report it
            results.append(exc)

    threads = [threading.Thread(target=phone) for _ in range(2)]
    threads[0].start()
    real_time.sleep(0.2)  # the first is inside the provider call, holding the flight's lock
    threads[1].start()
    for thread in threads:
        thread.join(timeout=30)
    engine.dispose()
    assert len(fs.provider.requests) == 1, results
    assert [r.state for r in results] == ["found", "found"]
    assert results[0].fetched_at == results[1].fetched_at


# -- the budget ----------------------------------------------------------------------------------


def test_a_spent_budget_is_reported_and_stops_the_refresh_before_any_call(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    assert fs.refresh(trip, leg).status_code == 200
    fs.clock.advance(hours=1)
    fs.spend([(10, 40), (5, 30), (2, 29)])  # 99 + the call above = 100 in the last 31 days
    body = fs.read(trip, leg).json()
    # The last day the window holds the 40 calls of 10 days ago is 20 days away.
    today = datetime.now(UTC).date()
    assert body["budget_exhausted_until"] == (today + timedelta(days=21)).isoformat()
    assert body["refreshable"] is False
    # The cache still answers: the last snapshot is shown, with the pause beside it.
    assert body["state"] == "found" and body["snapshot"]["departure"]["gate"] == "D11"
    before = len(fs.provider.requests)
    r = fs.refresh(trip, leg)
    assert r.status_code == 409 and r.json()["code"] == "flight_budget_exhausted"
    assert r.json()["budget_exhausted_until"] == body["budget_exhausted_until"]
    assert len(fs.provider.requests) == before and fs.used() == 100  # nothing more was reserved


def test_refresh_may_use_the_five_calls_the_poller_leaves(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    fs.spend([(10, 30), (5, 30), (2, 34)])  # 94: the poller's 95 is not yet reached
    assert fs.read(trip, leg).json()["budget_exhausted_until"] is None
    fs.spend([(1, 1)])  # 95: the poller is out of calls, a refresh still has five
    body = fs.read(trip, leg).json()
    assert body["budget_exhausted_until"] is None and body["refreshable"] is True
    for _ in range(5):
        assert fs.refresh(trip, leg).status_code == 200
        fs.clock.advance(minutes=16)
        sql(fs.env, "UPDATE app.flight_status SET fetched_at = fetched_at - interval '1 hour'")
    assert fs.used() == 100
    assert fs.refresh(trip, leg).status_code == 409


def test_the_days_ceiling_is_a_pause_until_tomorrow(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    fs.spend([(0, 20)])
    body = fs.read(trip, leg).json()
    tomorrow = datetime.now(UTC).date() + timedelta(days=1)
    assert body["budget_exhausted_until"] == tomorrow.isoformat() and body["refreshable"] is False
    r = fs.refresh(trip, leg)
    assert r.status_code == 409 and r.json()["code"] == "flight_budget_exhausted"
    assert fs.provider.requests == []


def test_the_budget_window_arithmetic() -> None:
    today, d = date(2026, 12, 10), timedelta(days=1)
    # The window alone: 100 calls today wait a month; 40 old + 60 new wait for the old to leave.
    assert _allowed_from(today, [(today, 100)], 100, None, 31) == today + 31 * d
    assert _allowed_from(today, [(today - 30 * d, 40), (today, 60)], 100, None, 31) == today + d
    # The day's ceiling alone, and the later of the two when both apply.
    assert _allowed_from(today, [(today, 20)], 100, 20, 31) == today + d
    assert _allowed_from(today, [(today - 30 * d, 80), (today, 20)], 100, 20, 31) == today + d
    assert _allowed_from(today, [(today, 19)], 100, 20, 31) is None
    assert _allowed_from(today, [], 100, 20, 31) is None
    # A budget of nothing is never.
    assert _allowed_from(today, [], 0, 20, 31) == today + 31 * d


def test_reading_the_budget_reserves_nothing(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    engine = create_engine(fs.env.database_url.replace("postgresql://", "postgresql+psycopg://", 1))
    for _ in range(3):
        assert window_resume_date(engine, "aviationstack", window_cap=100, daily_budget=20) is None
        assert fs.read(trip, leg).status_code == 200
    engine.dispose()
    assert fs.used() == 0


# -- the provider is down ------------------------------------------------------------------------


def test_a_provider_that_times_out_leaves_the_cache_alone_and_is_named(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    assert fs.refresh(trip, leg).status_code == 200
    kept = fs.read(trip, leg).json()
    fs.clock.advance(minutes=20)
    fs.provider.mode = "timeout"
    r = fs.refresh(trip, leg)
    assert r.status_code == 503, r.text
    assert r.json()["code"] == "flight_status_unavailable" and r.json()["reason"] == "timeout"
    assert KEY not in r.text and "access_key" not in r.text
    after = fs.read(trip, leg).json()
    # The last snapshot is still there, untouched, and the read says the provider is not usable.
    assert after["snapshot"] == kept["snapshot"] and after["fetched_at"] == kept["fetched_at"]
    assert after["provider_problem"] == "paused" and after["refreshable"] is False
    # While it is paused a second press makes no call at all.
    calls = len(fs.provider.requests)
    again = fs.refresh(trip, leg)
    assert again.status_code == 503 and again.json()["reason"] == "paused"
    assert len(fs.provider.requests) == calls


@pytest.mark.parametrize(
    ("mode", "reason", "problem"),
    [
        ("500", "http_error", "paused"),
        ("quota", "quota", "quota"),
        ("bad_key", "stopped", "stopped"),
    ],
)
def test_each_way_the_provider_can_refuse_is_named(
    fs: StatusEnv, mode: str, reason: str, problem: str
) -> None:
    trip, leg = _flight(fs.env)
    fs.provider.mode = mode
    r = fs.refresh(trip, leg)
    assert r.status_code == 503 and r.json()["code"] == "flight_status_unavailable"
    assert r.json()["reason"] == reason
    body = fs.read(trip, leg).json()
    assert body["state"] == "not_fetched" and body["provider_problem"] == problem
    assert body["refreshable"] is False
    if mode == "quota":
        assert r.json()["retry_after_seconds"] == 24 * 3600


def test_without_a_key_status_is_not_set_up(api_env: ApiEnv) -> None:
    provider, clock = Provider(), Clock(DEPARTURE - timedelta(hours=1))
    for client in _status_app(api_env, provider, clock, key=None):
        fs = StatusEnv(api_env, client, provider, clock)
        trip, leg = _flight(api_env)
        body = fs.read(trip, leg).json()
        assert body["provider_problem"] == "not_set_up" and body["refreshable"] is False
        assert body["budget_exhausted_until"] is None and body["state"] == "not_fetched"
        r = fs.refresh(trip, leg)
        assert r.status_code == 503 and r.json()["reason"] == "not_set_up"
        assert provider.requests == []


# -- stale ---------------------------------------------------------------------------------------


def test_a_value_30_minutes_past_its_scheduled_check_is_stale(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    assert fs.refresh(trip, leg).json()["stale"] is False
    engine = create_engine(fs.env.database_url.replace("postgresql://", "postgresql+psycopg://", 1))
    try:
        due = fs.clock.now - timedelta(minutes=30)
        assert status_cache.set_next_check(engine, "TP", "1234", date(2027, 1, 15), due)
        assert fs.read(trip, leg).json()["stale"] is False  # 30 minutes is not "more than"
        fs.clock.advance(seconds=1)
        assert fs.read(trip, leg).json()["stale"] is True
        status_cache.set_next_check(engine, "TP", "1234", date(2027, 1, 15), None)
        assert fs.read(trip, leg).json()["stale"] is False
    finally:
        engine.dispose()


def test_a_cancelled_flight_keeps_what_the_provider_left_out_as_unknown(fs: StatusEnv) -> None:
    trip, leg = _flight(fs.env)
    fs.provider.status = "cancelled"
    fs.provider.gate = None
    fs.provider.delay = None
    snap = fs.refresh(trip, leg).json()["snapshot"]
    assert snap["status"] == "cancelled"
    assert snap["departure"]["gate"] is None and snap["departure"]["delay_minutes"] is None
    with psycopg.connect(fs.env.database_url) as conn:
        stored = conn.execute("SELECT snapshot FROM app.flight_status").fetchone()
    assert stored is not None and "airline" not in json.dumps(stored[0])


def test_aviationstack_is_credited_only_while_it_is_in_use(fs: StatusEnv, api_env: ApiEnv) -> None:
    credits = {c["name"]: c for c in fs.client.get("/v1/attributions").json()}
    assert credits["Flight status"]["url"] == "https://aviationstack.com"
    assert credits["Flight status"]["text"] == "Flight status from aviationstack"
    assert "Flight status" not in {c["name"] for c in api_env.client.get("/v1/attributions").json()}
