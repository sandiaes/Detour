"""The flight poller (ADR 037, step 5): the schedule, change detection and the background run.

No call reaches aviationstack: the provider is a ``MockTransport`` serving a record built from the
documentation's example (``tests/fixtures/aviationstack/README.md``: nothing there is a recording),
and the clock is a fake one. The schedule and change detection are pure and tested without a
database; the run, the lock, catching up, the budget and the lifespan task use a real one.
"""

import asyncio
import copy
import json
import threading
import time as real_time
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
from sqlalchemy import Engine, create_engine

from detour_api.adapters.aviationstack import (
    ArrivalStatus,
    AviationstackClient,
    DepartureStatus,
    FlightStatus,
    parse_flight_status,
)
from detour_api.flights import background, changes, schedule
from detour_api.images.store import MemoryImageStore
from detour_api.main import create_app
from detour_api.settings import Settings
from tests.conftest import TEST_SECRET, ApiEnv
from tests.test_api_flights import FLIGHT, START, _fly
from tests.test_api_optimize import _trip
from tests.test_api_trips import sql

FIXTURES = Path(__file__).parent / "fixtures" / "aviationstack"
KEY = "test-key-0123456789abcdef"
# The leg of tests.test_api_flights: TP 1234, LIS -> FCO, 10:05 Lisbon time on START (UTC in
# January), 170 minutes long, so it lands at 12:55 UTC (13:55 in Rome).
DEPARTURE = datetime(2027, 1, 15, 10, 5, tzinfo=UTC)
ARRIVAL = datetime(2027, 1, 15, 12, 55, tzinfo=UTC)
DAY = date(2027, 1, 15)
M = timedelta(minutes=1)
H = timedelta(hours=1)


def snap(
    *,
    status: str = "scheduled",
    gate: str | None = None,
    terminal: str | None = None,
    delay: int | None = None,
    basis: str = "unknown",
    estimated: str | None = None,
    arrival_estimated: str | None = None,
    arrival_delay: int | None = None,
    fetched_at: datetime = DEPARTURE - 2 * H,
) -> FlightStatus:
    return FlightStatus.model_validate(
        {
            "status": status,
            "departure": DepartureStatus(
                terminal=terminal, gate=gate, delay_minutes=delay, estimated=estimated
            ),
            "arrival": ArrivalStatus(delay_minutes=arrival_delay, estimated=arrival_estimated),
            "time_basis": basis,
            "fetched_at": fetched_at,
        }
    )


# -- the scheduling table ------------------------------------------------------------------------


def test_the_six_checks_of_a_flight_follow_adr_036() -> None:
    assert schedule.moments(DEPARTURE, ARRIVAL, None) == [
        DEPARTURE - 3 * H,  # 07:05: the flight exists, terminal, first delay
        DEPARTURE - 90 * M,  # 08:35: gate
        DEPARTURE - 40 * M,  # 09:25: gate change, delay
        DEPARTURE - 10 * M,  # 09:55: last gate change
        DEPARTURE + 20 * M,  # 10:25: departed, or still delayed
        ARRIVAL + 15 * M,  # 13:10: landed, arrival gate and belt
    ]
    # Without a known arrival (no length or no arrival zone), there are five.
    assert len(schedule.moments(DEPARTURE, None, None)) == 5


def test_a_delay_moves_the_checks_still_to_come() -> None:
    late = schedule.moments(DEPARTURE, ARRIVAL, snap(delay=35))
    assert late == [m + 35 * M for m in schedule.moments(DEPARTURE, ARRIVAL, None)]
    # The arrival's own delay, when given, moves the last check instead of the departure's.
    own = schedule.moments(DEPARTURE, ARRIVAL, snap(delay=35, arrival_delay=10))
    assert own[-1] == ARRIVAL + 10 * M + 15 * M


def test_provider_times_are_used_only_on_a_known_clock() -> None:
    # The leg leaves at 10:05 in Lisbon; the provider estimates 10:50.
    local = snap(basis="local", estimated="2027-01-15T10:50:00+00:00", delay=5)
    assert schedule.expected_departure(DEPARTURE, local, "Europe/Lisbon") == DEPARTURE + 45 * M
    utc = snap(basis="utc", estimated="2027-01-15T10:50:00+00:00", delay=5)
    assert schedule.expected_departure(DEPARTURE, utc) == DEPARTURE + 45 * M
    # A local clock in Rome is an hour ahead of the instant it reads.
    rome = snap(basis="local", arrival_estimated="2027-01-15T14:10:00+00:00")
    assert schedule.expected_arrival(DEPARTURE, ARRIVAL, rome, "Europe/Rome") == ARRIVAL + 15 * M
    # On an unknown clock the times are not read: only the delay in minutes moves the leg's.
    unknown = snap(basis="unknown", estimated="2027-01-15T10:50:00+00:00", delay=5)
    assert schedule.expected_departure(DEPARTURE, unknown) == DEPARTURE + 5 * M
    assert schedule.provider_instant("2027-01-15T10:50:00", "utc", None) is None  # no offset


def test_the_next_check_is_the_first_one_not_yet_satisfied() -> None:
    checks = schedule.moments(DEPARTURE, ARRIVAL, None)

    def nxt(seen: datetime | None, polls: int = 0, s: FlightStatus | None = None) -> Any:
        return schedule.next_check(checks, seen=seen, snapshot=s, polls=polls)

    assert nxt(None) == DEPARTURE - 3 * H
    assert nxt(DEPARTURE - 2 * H) == DEPARTURE - 90 * M
    assert nxt(DEPARTURE - 90 * M) == DEPARTURE - 40 * M  # an answer at a check satisfies it
    # An answer after a pause satisfies every check before it: one call, not one per check.
    assert nxt(DEPARTURE + 25 * M) == ARRIVAL + 15 * M
    assert nxt(ARRIVAL + 15 * M) is None  # every check done
    assert nxt(DEPARTURE - 2 * H, s=snap(status="cancelled")) is None
    assert nxt(DEPARTURE + H, s=snap(status="landed")) is None
    assert nxt(DEPARTURE + H, s=snap(status="active")) == ARRIVAL + 15 * M
    assert nxt(DEPARTURE - 2 * H, polls=5) == DEPARTURE - 90 * M
    assert nxt(DEPARTURE - 2 * H, polls=schedule.MAX_POLLS) is None  # six calls a flight, at most


def test_a_check_is_due_from_its_moment_until_the_flight_is_long_over() -> None:
    checks = schedule.moments(DEPARTURE, ARRIVAL, None)
    first = checks[0]
    assert schedule.is_due(checks, first, first) is True
    assert schedule.is_due(checks, first, first - timedelta(seconds=1)) is False
    assert schedule.is_due(checks, None, first) is False
    # A day after the flight, the missed checks are history: no call is made for them.
    assert schedule.is_due(checks, first, checks[-1] + schedule.GIVE_UP_AFTER) is True
    late = checks[-1] + schedule.GIVE_UP_AFTER + timedelta(seconds=1)
    assert schedule.is_due(checks, first, late) is False


# -- change detection on recorded snapshots ------------------------------------------------------

FIXTURE_DAY = date(2019, 12, 12)
FIXTURE_DEPARTURE = datetime(2019, 12, 12, 4, 20, tzinfo=UTC)


def fixture(name: str, **changes_: Any) -> FlightStatus:
    """A fixture's record (AA 1004 from SFO), optionally changed in its departure block."""
    doc = json.loads((FIXTURES / name).read_text())
    for key, value in changes_.items():
        doc["data"][0]["departure"][key] = value
    status = parse_flight_status(
        doc, "AA", "1004", FIXTURE_DAY, fetched_at=FIXTURE_DEPARTURE - 2 * H, from_airport="SFO"
    )
    assert status is not None
    return status


def detect(
    memory: changes.Memory, status: FlightStatus, now: datetime = FIXTURE_DEPARTURE - 2 * H
) -> list[changes.Change]:
    leaves = schedule.expected_departure(FIXTURE_DEPARTURE, status)
    return changes.detect(
        memory,
        status,
        now=now,
        expected_departure=leaves,
        scheduled_departure=FIXTURE_DEPARTURE,
    )


def test_a_gate_assigned_then_changed_on_the_documented_records() -> None:
    nothing = changes.Memory()
    # No gate, no terminal, no delay: nothing to say.
    assert detect(nothing, fixture("flights-missing-gate-variant.json")) == []
    scheduled = fixture("flights-scheduled-variant.json")
    (assigned,) = detect(nothing, scheduled)
    assert assigned == changes.Change("gate_assigned", "D11", None, "2", alert=True)
    memory = changes.remember([("gate_assigned", "D11")])
    assert detect(memory, scheduled) == []  # the same gate again is not news
    # The gate goes missing from one answer: no event, and its return is not "assigned" again.
    assert detect(memory, fixture("flights-scheduled-variant.json", gate=None)) == []
    (changed,) = detect(memory, fixture("flights-scheduled-variant.json", gate="D14"))
    assert changed == changes.Change("gate_changed", "D14", "D11", "2", alert=True)


def test_a_delay_is_recorded_when_it_moves_15_minutes_from_the_last_one() -> None:
    memory = changes.remember([("gate_assigned", "D11")])
    assert detect(memory, fixture("flights-scheduled-variant.json", delay=10)) == []
    (late,) = detect(memory, fixture("flights-scheduled-variant.json", delay=15))
    assert (late.kind, late.value, late.previous, late.alert) == ("delay_changed", "15", "0", True)
    memory = changes.remember([("gate_assigned", "D11"), ("delay_changed", "15")])
    assert detect(memory, fixture("flights-scheduled-variant.json", delay=29)) == []
    (more,) = detect(memory, fixture("flights-scheduled-variant.json", delay=30))
    assert (more.value, more.previous) == ("30", "15")
    # Back to 0 is "now on time": an alert too.
    memory = changes.remember(
        [("gate_assigned", "D11"), ("delay_changed", "15"), ("delay_changed", "30")]
    )
    (on_time,) = detect(memory, fixture("flights-scheduled-variant.json", delay=0))
    assert (on_time.value, on_time.previous, on_time.alert) == ("0", "30", True)
    # An unknown delay says nothing.
    assert detect(memory, fixture("flights-scheduled-variant.json", delay=None)) == []


def test_cancelled_and_diverted_are_alerts_departed_and_landed_are_not() -> None:
    (cancelled,) = detect(changes.Memory(), fixture("flights-cancelled-variant.json"))
    assert cancelled == changes.Change("cancelled", None, None, None, alert=True)
    already = changes.remember([("cancelled", None)])
    assert detect(already, fixture("flights-cancelled-variant.json")) == []
    # Seen more than 12 hours after the scheduled departure, it is recorded and not sent.
    stale = detect(
        changes.Memory(), fixture("flights-cancelled-variant.json"), FIXTURE_DEPARTURE + 13 * H
    )
    assert stale == [changes.Change("cancelled", None, None, None, alert=False)]
    diverted = fixture("flights-scheduled-variant.json")
    diverted = diverted.model_copy(update={"status": "diverted"})
    kinds = {(c.kind, c.alert) for c in detect(changes.Memory(), diverted)}
    # A diverted flight has left: its gate is recorded, not alerted.
    assert kinds == {("diverted", True), ("gate_assigned", False)}
    landed = detect(
        changes.Memory(), fixture("flights-landed-variant.json"), FIXTURE_DEPARTURE + 4 * H
    )
    assert {(c.kind, c.value, c.alert) for c in landed} == {
        ("landed", None, False),
        ("gate_assigned", "D11", False),
    }  # its 13-minute delay is under 15: no delay event
    active = fixture("flights-scheduled-variant.json").model_copy(update={"status": "active"})
    memory = changes.remember([("gate_assigned", "D11")])
    assert detect(memory, active, FIXTURE_DEPARTURE + 20 * M) == [
        changes.Change("departed", None, None, None, alert=False)
    ]


def test_no_alert_for_a_moment_already_past() -> None:
    late_gate = fixture("flights-scheduled-variant.json", gate="D20", delay=30)
    memory = changes.remember([("gate_assigned", "D11")])
    before = detect(memory, late_gate, FIXTURE_DEPARTURE + 20 * M)  # the flight leaves at +30
    assert {(c.kind, c.alert) for c in before} == {("gate_changed", True), ("delay_changed", True)}
    after = detect(memory, late_gate, FIXTURE_DEPARTURE + 31 * M)
    assert {(c.kind, c.alert) for c in after} == {("gate_changed", False), ("delay_changed", False)}


# -- the run, on a database ----------------------------------------------------------------------


@dataclass
class Feed:
    """aviationstack, as far as these tests go: the documentation's example turned into TP 1234
    leaving Lisbon at 10:05 and landing in Rome at 13:55, both on START."""

    requests: list[httpx.Request] = field(default_factory=list)
    mode: str = "ok"
    status: str = "scheduled"
    gate: str | None = None
    terminal: str | None = "1"
    delay: int | None = None
    pause: float = 0.0

    def record(self) -> dict[str, Any]:
        doc = json.loads((FIXTURES / "flights-scheduled-variant.json").read_text())
        record: dict[str, Any] = copy.deepcopy(doc["data"][0])
        late = self.delay or 0
        record.update(
            flight_date=START,
            flight_status=self.status,
            flight={"number": "1234", "iata": "TP1234", "icao": "TAP1234"},
        )
        record["departure"].update(
            iata="LIS",
            timezone="Europe/Lisbon",
            terminal=self.terminal,
            gate=self.gate,
            delay=self.delay,
            scheduled=f"{START}T10:05:00+00:00",
            estimated=(DEPARTURE + late * M).strftime("%Y-%m-%dT%H:%M:00+00:00"),
        )
        record["arrival"].update(
            iata="FCO",
            timezone="Europe/Rome",
            gate=None,
            baggage=None,
            delay=None,
            scheduled=f"{START}T13:55:00+00:00",
            estimated=(datetime(2027, 1, 15, 13, 55) + late * M).strftime(
                "%Y-%m-%dT%H:%M:00+00:00"
            ),
        )
        return record

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.pause:
            real_time.sleep(self.pause)
        if self.mode == "timeout":
            raise httpx.ConnectTimeout("simulated", request=request)
        data = [] if self.mode == "empty" else [self.record()]
        return httpx.Response(200, json={"pagination": {"count": len(data)}, "data": data})


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@dataclass
class PollEnv:
    env: ApiEnv
    engine: Engine
    feed: Feed
    clock: Clock
    settings: Settings
    client: AviationstackClient

    def run(self) -> background.RunReport | None:
        return background.run_once(self.engine, self.client, self.clock)

    def at(self, moment: datetime) -> "PollEnv":
        self.clock.now = moment
        return self

    def row(self) -> tuple[Any, ...]:
        rows = sql(
            self.env,
            "SELECT result, polls, last_attempt_at, next_check_at, fetched_at"
            " FROM app.flight_status",
        )
        assert len(rows) == 1, rows
        return rows[0]

    def events(self) -> list[tuple[Any, ...]]:
        return sql(
            self.env,
            "SELECT kind, value, previous, terminal, alert FROM app.flight_event ORDER BY id",
        )

    def spend(self, rows: list[tuple[int, int]]) -> None:
        for ago, calls in rows:
            sql(
                self.env,
                "INSERT INTO app.provider_usage (provider, usage_date, calls)"
                " VALUES ('aviationstack', (now() AT TIME ZONE 'UTC')::date - %s, %s)",
                ago,
                calls,
            )


def _settings(env: ApiEnv) -> Settings:
    return Settings(
        environment="test",
        token_secret=TEST_SECRET,
        database_url=env.database_url,
        rate_limit_enabled=False,
        aviationstack_key=SecretStr(KEY),
        aviationstack_min_interval_seconds=0,
    )


@pytest.fixture
def pe(api_env: ApiEnv) -> Iterator[PollEnv]:
    """A poller with the provider switched on, four hours before TP 1234 leaves: nothing is due."""
    feed, clock = Feed(), Clock(DEPARTURE - 4 * H)
    settings = _settings(api_env)
    engine = create_engine(
        api_env.database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    )
    client = AviationstackClient(settings, engine, httpx.MockTransport(feed), utcnow=clock)
    yield PollEnv(api_env, engine, feed, clock, settings, client)
    engine.dispose()


def _flight(env: ApiEnv, **over: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """A dated trip with TP 1234 on day 1: the trip and the leg."""
    trip, plan = _trip(env, start_date=START)
    body = {"start_time": "10:05:00", "duration_minutes": 170, **over}
    r = _fly(env, plan, **body)
    assert r.status_code == 201, r.text
    return trip, r.json()


def _other(**flight: Any) -> dict[str, Any]:
    """The transport of TP 1234 with some of its flight fields changed."""
    return {"flight": {**FLIGHT["flight"], **flight}}


def _legs(pe: PollEnv, now: datetime) -> list[background.DueFlight]:
    with pe.engine.begin() as conn:
        return background.due_flights(conn, now)


@pytest.mark.db
def test_the_due_flight_query(pe: PollEnv) -> None:
    trip, leg = _flight(pe.env)
    # Not before the first check, 3 hours before departure.
    assert _legs(pe, DEPARTURE - 3 * H - timedelta(seconds=1)) == []
    (due,) = _legs(pe, DEPARTURE - 3 * H)
    assert (due.leg.carrier, due.leg.number, due.leg.departure_date) == ("TP", "1234", DAY)
    assert due.check_at == DEPARTURE - 3 * H and due.tracked is None
    assert (due.leg.from_airport, due.leg.departure_tz, due.leg.arrival_tz) == (
        "LIS",
        "Europe/Lisbon",
        "Europe/Rome",
    )
    assert str(due.leg.item_id) == leg["id"]
    # The partner's trip holding the same flight is the same flight: one entry, one call.
    _flight(pe.env)
    assert len(_legs(pe, DEPARTURE - 2 * H)) == 1
    # Another flight due earlier comes first.
    _flight(pe.env, start_time="09:00:00", transport=_other(number="99"))
    assert [d.leg.number for d in _legs(pe, DEPARTURE - H)] == ["99", "1234"]
    # A flight without a start time, or without a departure zone, has no moments: never due.
    _, plan = _trip(pe.env, start_date=START)
    assert _fly(pe.env, plan, transport=_other(number="7")).status_code == 201
    no_zone = _fly(
        pe.env, plan, start_time="09:00:00", transport=_other(number="8", departure_tz=None)
    )
    assert no_zone.status_code == 201, no_zone.text
    assert [d.leg.number for d in _legs(pe, DEPARTURE - H)] == ["99", "1234"]
    # A trip marked as past is not polled.
    sql(
        pe.env,
        "UPDATE app.trip SET status = 'past', archived_at = now() WHERE id <> %s",
        trip["id"],
    )
    assert [d.leg.number for d in _legs(pe, DEPARTURE - H)] == ["1234"]
    sql(pe.env, "UPDATE app.trip SET status = 'past', archived_at = now()")
    assert _legs(pe, DEPARTURE - H) == []


@pytest.mark.db
def test_a_run_with_nothing_due_makes_no_call_and_writes_nothing(pe: PollEnv) -> None:
    _flight(pe.env)
    for _ in range(3):
        report = pe.run()
        assert report is not None and report.outcome == "nothing_due" and report.due == 0
    assert pe.feed.requests == []
    assert sql(pe.env, "SELECT count(*) FROM app.flight_status") == [(0,)]
    assert sql(pe.env, "SELECT count(*) FROM app.provider_usage") == [(0,)]


@pytest.mark.db
def test_each_check_makes_one_call_and_plans_the_next(pe: PollEnv) -> None:
    _flight(pe.env)
    checks = schedule.moments(DEPARTURE, ARRIVAL, None)
    for number, moment in enumerate(checks, start=1):
        pe.at(moment)
        report = pe.run()
        assert report is not None and report.outcome == "found", (moment, report)
        assert len(pe.feed.requests) == number
        assert pe.run() is not None and len(pe.feed.requests) == number  # done: not due again
        result, polls, attempt, next_check, fetched = pe.row()
        assert (result, polls, attempt, fetched) == ("found", number, moment, moment)
        assert next_check == (checks[number] if number < len(checks) else None)
    # What leaves the server: the flight code and the departure airport.
    assert dict(pe.feed.requests[0].url.params) == {
        "access_key": KEY,
        "flight_iata": "TP1234",
        "dep_iata": "LIS",
    }
    pe.at(ARRIVAL + 5 * H)
    assert pe.run() is not None and len(pe.feed.requests) == len(checks)


@pytest.mark.db
def test_a_second_run_returns_at_once_while_the_lock_is_held(pe: PollEnv) -> None:
    _flight(pe.env)
    pe.at(DEPARTURE - 3 * H)
    with psycopg.connect(pe.env.database_url, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (background.LOCK_KEY,))
        started = real_time.monotonic()
        assert pe.run() is None
        assert real_time.monotonic() - started < 2
        assert pe.feed.requests == []
    assert pe.run() is not None and len(pe.feed.requests) == 1  # the lock is free again


@pytest.mark.db
def test_two_runs_at_once_make_one_call(pe: PollEnv) -> None:
    _flight(pe.env)
    pe.at(DEPARTURE - 3 * H)
    pe.feed.pause = 0.6
    results: list[background.RunReport | None] = []

    def go() -> None:
        results.append(pe.run())

    threads = [threading.Thread(target=go) for _ in range(2)]
    threads[0].start()
    real_time.sleep(0.2)
    threads[1].start()
    for thread in threads:
        thread.join(timeout=30)
    assert len(pe.feed.requests) == 1
    # The second run found the lock held and returned without waiting for the first.
    assert sorted(r.outcome if r else "locked" for r in results) == ["found", "locked"]


@pytest.mark.db
def test_catching_up_after_a_pause_is_one_call_and_no_alert_for_what_is_past(pe: PollEnv) -> None:
    """The server slept from 4 hours before the departure until 25 minutes after it: five checks
    are overdue. One call catches up; the gate and the departure are recorded, not alerted."""
    _flight(pe.env)
    pe.feed.gate, pe.feed.status = "B12", "active"
    pe.at(DEPARTURE + 25 * M)
    report = pe.run()
    assert report is not None and report.outcome == "found"
    assert len(pe.feed.requests) == 1
    assert report.events == 2 and report.alerts == 0
    assert pe.events() == [
        ("gate_assigned", "B12", None, "1", False),
        ("departed", None, None, None, False),
    ]
    assert pe.row()[1] == 1  # one scheduled call spent, not five
    assert pe.row()[3] == ARRIVAL + 15 * M  # what is left is the arrival check
    pe.at(DEPARTURE + 26 * M)
    assert pe.run() is not None and len(pe.feed.requests) == 1
    # Landed at the arrival check: recorded, never alerted, and nothing more is asked.
    pe.feed.status = "landed"
    pe.at(ARRIVAL + 15 * M)
    assert pe.run() is not None and len(pe.feed.requests) == 2
    assert pe.events()[-1] == ("landed", None, None, None, False)
    assert pe.row()[3] is None
    pe.at(ARRIVAL + 2 * H)
    assert pe.run() is not None and len(pe.feed.requests) == 2


@pytest.mark.db
def test_a_flight_long_over_is_not_caught_up(pe: PollEnv) -> None:
    _flight(pe.env)
    pe.at(ARRIVAL + 15 * M + schedule.GIVE_UP_AFTER + M)
    report = pe.run()
    assert report is not None and report.outcome == "nothing_due"
    assert pe.feed.requests == []


@pytest.mark.db
def test_changes_are_recorded_once_as_the_flight_moves(pe: PollEnv) -> None:
    _flight(pe.env)
    steps: list[tuple[datetime, dict[str, Any], list[tuple[Any, ...]]]] = [
        (DEPARTURE - 3 * H, {}, []),
        (DEPARTURE - 90 * M, {"gate": "D11"}, [("gate_assigned", "D11", None, "1", True)]),
        (
            DEPARTURE - 40 * M,
            {"gate": "D14", "delay": 20},
            [("gate_changed", "D14", "D11", "1", True), ("delay_changed", "20", "0", None, True)],
        ),
    ]
    seen: list[tuple[Any, ...]] = []
    for moment, feed, new in steps:
        for key, value in feed.items():
            setattr(pe.feed, key, value)
        pe.at(moment)
        assert pe.run() is not None
        seen += new
        assert pe.events() == seen, moment
    # The delay moved the checks still to come: the next one is 40 minutes before the new
    # departure (10:25), so a gate change in the extra 20 minutes is still seen.
    assert pe.row()[3] == DEPARTURE + 20 * M - 40 * M
    # The same answer again writes nothing new.
    pe.at(DEPARTURE + 20 * M - 10 * M)
    assert pe.run() is not None
    assert pe.events() == seen
    # Cancelled at the next check: an alert, and the flight is not looked at again.
    pe.feed.status = "cancelled"
    pe.at(DEPARTURE + 20 * M + 20 * M)
    report = pe.run()
    assert report is not None and report.outcome == "found"
    assert pe.events()[-1] == ("cancelled", None, None, None, True)
    assert pe.row()[3] is None


@pytest.mark.db
def test_the_budget_stops_the_poller_before_any_call(pe: PollEnv) -> None:
    _flight(pe.env)
    pe.spend([(10, 40), (5, 30), (2, 25)])  # 95: the poller's share of any 31 days is spent
    pe.at(DEPARTURE - 3 * H)
    report = pe.run()
    assert report is not None and (report.outcome, report.due) == ("budget", 1)
    assert pe.feed.requests == []
    assert sql(pe.env, "SELECT count(*) FROM app.flight_status") == [(0,)]  # still due
    used = sql(pe.env, "SELECT sum(calls) FROM app.provider_usage")[0][0]
    assert used == 95  # nothing more was reserved
    # The five calls kept for "Refresh now" are still there.
    assert pe.client.flight_status("TP", "1234", DAY, refresh=True) is not None


@pytest.mark.db
def test_a_failed_call_is_one_attempt_per_check(pe: PollEnv) -> None:
    trip, leg = _flight(pe.env)
    pe.feed.mode = "timeout"
    pe.at(DEPARTURE - 3 * H)
    report = pe.run()
    assert report is not None and (report.outcome, report.reason) == ("unavailable", "timeout")
    assert len(pe.feed.requests) == 1
    result, polls, attempt, next_check, fetched = pe.row()
    assert (result, polls, attempt, fetched) == ("pending", 1, DEPARTURE - 3 * H, None)
    assert next_check == DEPARTURE - 90 * M
    # A minute later the breaker has closed again, and the check is not retried.
    pe.client = AviationstackClient(
        pe.settings, pe.engine, httpx.MockTransport(pe.feed), utcnow=pe.clock
    )
    pe.at(DEPARTURE - 3 * H + 5 * M)
    assert pe.run() is not None and len(pe.feed.requests) == 1
    # The read still says nothing is known yet.
    r = pe.env.client.get(
        f"/v1/trips/{trip['id']}/flights/{leg['id']}/status", headers=pe.env.headers
    )
    assert r.status_code == 200 and r.json()["state"] == "not_fetched"
    # The next check gets an answer.
    pe.feed.mode = "ok"
    pe.at(DEPARTURE - 90 * M)
    assert pe.run() is not None and len(pe.feed.requests) == 2
    assert pe.row()[:2] == ("found", 2)


@pytest.mark.db
def test_a_refusal_before_any_call_leaves_the_check_due(pe: PollEnv) -> None:
    _flight(pe.env)
    pe.settings = pe.settings.model_copy(update={"aviationstack_min_interval_seconds": 60})
    pe.client = AviationstackClient(
        pe.settings, pe.engine, httpx.MockTransport(pe.feed), utcnow=pe.clock
    )
    assert pe.client.flight_status("TP", "1234", DAY) is not None  # someone else's call
    pe.at(DEPARTURE - 3 * H)
    report = pe.run()
    assert report is not None and (report.outcome, report.reason) == ("unavailable", "paced")
    assert len(pe.feed.requests) == 1
    assert sql(pe.env, "SELECT count(*) FROM app.flight_status") == [(0,)]


@pytest.mark.db
def test_without_a_key_the_poller_makes_no_call(pe: PollEnv) -> None:
    _flight(pe.env)
    off = AviationstackClient(
        pe.settings.model_copy(update={"aviationstack_key": None}),
        pe.engine,
        httpx.MockTransport(pe.feed),
    )
    pe.at(DEPARTURE - 3 * H)
    report = background.run_once(pe.engine, off, pe.clock)
    assert report is not None and (report.outcome, report.reason) == ("off", "not_set_up")
    assert pe.feed.requests == []


@pytest.mark.db
def test_a_flight_nobody_holds_or_long_past_is_deleted_with_its_events(pe: PollEnv) -> None:
    trip, leg = _flight(pe.env)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    assert pe.run() is not None and len(pe.events()) == 1
    # Seven days after the arrival the row and its events go.
    pe.at(ARRIVAL + timedelta(days=7) + M)
    assert pe.run() is not None
    assert sql(pe.env, "SELECT count(*) FROM app.flight_status") == [(0,)]
    assert pe.events() == []
    # A flight whose leg is deleted goes at the next run, whatever its retention.
    pe.at(DEPARTURE - 90 * M)
    assert pe.run() is not None and len(pe.events()) == 1
    r = pe.env.client.delete(f"/v1/items/{leg['id']}", headers=pe.env.headers)
    assert r.status_code in (200, 204), r.text
    assert pe.run() is not None
    assert sql(pe.env, "SELECT count(*) FROM app.flight_status") == [(0,)]
    assert pe.events() == []
    del trip


@pytest.mark.db
def test_a_refresh_satisfies_the_checks_it_overtakes_and_records_its_changes(
    pe: PollEnv,
) -> None:
    trip, leg = _flight(pe.env)
    pe.feed.gate = "D11"
    app = create_app(
        pe.settings,
        aviationstack_transport=httpx.MockTransport(pe.feed),
        clock=pe.clock,
        file_store=MemoryImageStore(),
    )
    pe.at(DEPARTURE - 80 * M)
    with TestClient(app) as client:
        r = client.post(
            f"/v1/trips/{trip['id']}/flights/{leg['id']}/status/refresh", headers=pe.env.headers
        )
        assert r.status_code == 200, r.text
        assert app.state.flight_poller is None  # never started in tests unless asked
    assert pe.events() == [("gate_assigned", "D11", None, "1", True)]
    result, polls, _, next_check, _ = pe.row()
    assert (result, polls, next_check) == ("found", 0, DEPARTURE - 40 * M)  # not a scheduled call
    # The poller has nothing to do until then, and does not assign the gate again.
    pe.at(DEPARTURE - 41 * M)
    assert pe.run() is not None and len(pe.feed.requests) == 1
    pe.at(DEPARTURE - 40 * M)
    assert pe.run() is not None and len(pe.feed.requests) == 2
    assert len(pe.events()) == 1


# -- the task in the API's lifespan --------------------------------------------------------------


@pytest.mark.db
def test_the_lifespan_starts_the_poller_and_stops_it_on_shutdown(pe: PollEnv) -> None:
    _flight(pe.env)
    pe.at(DEPARTURE - 3 * H)
    app = create_app(
        pe.settings,
        aviationstack_transport=httpx.MockTransport(pe.feed),
        clock=pe.clock,
        file_store=MemoryImageStore(),
        flight_poller=True,
        flight_poller_interval=0.05,
    )
    with TestClient(app):
        poller = app.state.flight_poller
        assert poller is not None and poller.running
        deadline = real_time.monotonic() + 10
        while poller.runs < 3 and real_time.monotonic() < deadline:
            real_time.sleep(0.05)
        assert poller.runs >= 3
    assert not poller.running
    # Many runs, one due check: one call.
    assert len(pe.feed.requests) == 1
    assert pe.row()[:2] == ("found", 1)


@pytest.mark.db
def test_the_poller_does_not_start_without_a_key_or_when_switched_off(pe: PollEnv) -> None:
    no_key = pe.settings.model_copy(update={"aviationstack_key": None})
    switched_off = pe.settings.model_copy(
        update={"flight_poller_enabled": False, "environment": "local"}
    )
    for settings, asked in ((no_key, True), (switched_off, None), (pe.settings, None)):
        app = create_app(
            settings,
            aviationstack_transport=httpx.MockTransport(pe.feed),
            file_store=MemoryImageStore(),
            flight_poller=asked,
        )
        with TestClient(app):
            assert app.state.flight_poller is None, settings


def test_stop_waits_for_the_run_in_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    """The task ends between runs: a stop during a run waits for it, then the loop returns."""
    events: list[str] = []

    def slow_run(*_: Any, **__: Any) -> None:
        events.append("run")
        real_time.sleep(0.2)
        events.append("ran")

    monkeypatch.setattr(background, "run_once", slow_run)

    async def main() -> None:
        poller = background.FlightPoller(None, None, lambda: DEPARTURE, interval=60)  # type: ignore[arg-type]
        poller.start()
        assert poller.running
        await asyncio.sleep(0.05)
        await poller.stop()
        assert not poller.running

    asyncio.run(main())
    assert events == ["run", "ran"]


# -- whose flights may use the provider (step 7 review) ------------------------------------------


@pytest.mark.db
def test_with_a_people_list_only_their_trips_decide_what_is_polled(pe: PollEnv) -> None:
    """Anyone can register and add the owner's flight. Without DETOUR_FLIGHT_STATUS_PERSON_IDS a
    stranger's earlier-leaving copy, from another airport, decides what is asked; with it, only the
    listed people's legs count, and a stranger's own flight is never polled."""
    _, leg = _flight(pe.env)
    stranger = replace(pe.env, headers=pe.env.other_installation())
    _, theirs = _flight(stranger, start_time="06:00:00", transport=_other(from_airport="OPO"))
    _, other_flight = _flight(stranger, transport=_other(number="99"))
    now = DEPARTURE - H
    # Everyone's legs: TP 1234 is the stranger's 06:00 from Porto, and their TP 99 is due too.
    assert {str(d.leg.item_id) for d in _legs(pe, now)} == {theirs["id"], other_flight["id"]}
    owner = frozenset({pe.env.installation_id})  # a person's id is its first phone's id
    with pe.engine.begin() as conn:
        listed = background.due_flights(conn, now, owner)
    (due,) = listed
    assert str(due.leg.item_id) == leg["id"] and due.leg.from_airport == "LIS"
    # The run asks for the owner's flight from the owner's airport, and for nothing else.
    pe.at(now)
    report = background.run_once(pe.engine, pe.client, pe.clock, allowed=owner)
    assert report is not None and report.due == 1 and report.outcome == "found"
    (request,) = pe.feed.requests
    assert request.url.params["dep_iata"] == "LIS"
