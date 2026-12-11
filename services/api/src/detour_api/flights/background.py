"""The flight poller: a background task inside the API (ADR 037, decision 1; plan step 5).

It looks at the flights of trips that are not past, at the moments of ADR 036's schedule, so the
status is fresh and changes are recorded while nobody has the app open. It is made for Render Free,
like the photo resolver (``images/background.py``):

* **inside the API process:** one asyncio task, started in the API's ``lifespan`` and stopped on
  shutdown, that wakes every 60 seconds. No Supabase Cron, no ``pg_net``, no internal endpoint or
  secret, no second Render service: it uses the hours the API already runs (the UptimeRobot monitor
  keeps it awake);
* **single-flight:** each run takes a Postgres advisory lock **without waiting**; a run that finds
  it held returns at once, so two processes (a deploy overlapping the old one) never poll together;
* **at most one call a run:** the provider allows one call a minute (ADR 036 decision 9), so the
  next due flight waits for the next run. The call goes through the same client as "Refresh now",
  so the pacing, the one-call-in-flight lock, the circuit breaker and the budget are shared;
* **idempotent:** a run that finds nothing due does nothing and makes no call. A run reads only the
  database to decide; every answer and every attempt is written before the run ends;
* **resumable:** all its state is in the database (``app.flight_status``, ``app.flight_event``),
  so after a restart or a pause it carries on. Overdue checks of one flight cost **one** call
  (:mod:`detour_api.flights.schedule`), and a change seen after its moment is recorded without an
  alert (:mod:`detour_api.flights.changes`).

If the poller is not running, status on read and "Refresh now" (step 4) still work.

It also keeps the cache to its retention (ADR 036 decision 7): a row is deleted 7 days after the
flight's arrival, or as soon as no leg of any trip refers to the flight; its events go with it.
"""

import asyncio
import contextlib
import uuid
from collections.abc import Callable, Set
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal

import structlog
from pydantic import ValidationError
from sqlalchemy import Connection, Engine, text

from detour_api.adapters.aviationstack import (
    AviationstackClient,
    FlightBudgetExhausted,
    ProviderUnavailable,
)
from detour_api.adapters.fcm import PushSender
from detour_api.flights import access, alerts, schedule, tracking
from detour_api.flights import times as flight_times
from detour_api.flights.tracking import FlightLeg, Tracked
from detour_api.models.trips import TransportInfo

log = structlog.get_logger("detour.flights.poller")

# Postgres advisory lock key of the poller ("ADR 037" as a number); one per database.
LOCK_KEY = 37_037_037
INTERVAL_SECONDS = 60.0
# The adapter refused before making a call: nothing was spent, the check stays due.
NO_CALL_REASONS = frozenset({"disabled", "busy", "paced", "paused", "database"})
# A flight is looked at from 3 h before its departure until 6 h after its last check, and a
# departure is at most about 14 h either side of UTC midnight: only legs on these local dates can
# be due, whatever the time of day.
DAYS_BEFORE = 2
DAYS_AFTER = 1

Outcome = Literal["nothing_due", "off", "found", "not_yet_available", "budget", "unavailable"]


@dataclass(frozen=True)
class DueFlight:
    leg: FlightLeg
    check_at: datetime  # the earliest check not yet satisfied
    tracked: Tracked | None


@dataclass(frozen=True)
class RunReport:
    due: int
    outcome: Outcome
    reason: str | None = None
    events: int = 0
    alerts: int = 0
    pushed: int = 0  # alerts handed to FCM in this run's sweep (ADR 037, step 6)
    purged: int = 0
    next_check_at: datetime | None = None


def flight_legs(
    conn: Connection, today: date, allowed: Set[uuid.UUID] = frozenset()
) -> list[FlightLeg]:
    """Every flight leg of a trip that is not past, on a local date around ``today``, with its
    airline code, number, a dated day, a start time and a departure zone; one per flight (the
    earliest departure of the legs that hold it, ties by leg id), in key order. With ``allowed``
    (``DETOUR_FLIGHT_STATUS_PERSON_IDS``), only legs of trips one of those people is on: nobody
    else's leg decides what is asked or when (``flights/access.py``)."""
    rows = conn.execute(
        text(
            "SELECT i.id, i.start_time, i.duration_minutes, i.transport, d.date"
            " FROM app.itinerary_item i"
            " JOIN app.itinerary_day d ON d.id = i.day_id"
            " JOIN app.itinerary it ON it.id = d.itinerary_id"
            " JOIN app.trip t ON t.id = it.trip_id"
            " WHERE t.status = 'active' AND i.type = 'transport'"
            " AND i.transport ->> 'mode' = 'flight'"
            " AND i.transport -> 'flight' ->> 'carrier' IS NOT NULL"
            " AND i.transport -> 'flight' ->> 'number' IS NOT NULL"
            " AND i.start_time IS NOT NULL"
            " AND d.date BETWEEN :first AND :last"
            # flights/access.py: only the trips of DETOUR_FLIGHT_STATUS_PERSON_IDS, when set
            " AND (:everyone OR EXISTS (SELECT 1 FROM app.trip_member am"
            " WHERE am.trip_id = t.id AND am.person_id = ANY(CAST(:allowed AS uuid[]))))"
            " ORDER BY i.id"
        ),
        {
            "first": today - timedelta(days=DAYS_BEFORE),
            "last": today + timedelta(days=DAYS_AFTER),
            **access.params(allowed),
        },
    ).all()
    best: dict[tuple[str, str, date], FlightLeg] = {}
    for item_id, start, minutes, transport, day in rows:
        try:
            info = flight_times.annotate(TransportInfo(**transport), day, start, minutes)
        except (ValidationError, TypeError):
            continue  # a stored value the model no longer reads: no status for it
        flight = info.flight
        if flight is None or flight.carrier is None or flight.number is None:
            continue
        if flight.departure_at is None:
            continue  # no departure zone: the moments of its checks are unknown
        leg = FlightLeg(
            item_id=item_id,
            carrier=flight.carrier,
            number=flight.number,
            departure_date=day,
            from_airport=flight.from_airport,
            start_time=start,
            departure_tz=flight.departure_tz,
            departure_at=flight.departure_at,
            arrival_at=flight.arrival_at,
            arrival_tz=flight.arrival_tz,
        )
        key = (leg.carrier, leg.number, leg.departure_date)
        held = best.get(key)
        if held is None or (leg.departure_at, str(leg.item_id)) < (
            held.departure_at,
            str(held.item_id),
        ):
            best[key] = leg
    return [best[k] for k in sorted(best)]


def due_flights(
    conn: Connection, now: datetime, allowed: Set[uuid.UUID] = frozenset()
) -> list[DueFlight]:
    """The flights a call should be made for now, the oldest check first, ties by key."""
    out: list[DueFlight] = []
    for leg in flight_legs(conn, now.date(), allowed):
        tracked = tracking.load(conn, leg.carrier, leg.number, leg.departure_date)
        snapshot = tracked.status if tracked is not None else None
        checks = tracking.checks_for(leg, snapshot)
        upcoming = schedule.next_check(
            checks,
            seen=tracked.seen if tracked is not None else None,
            snapshot=snapshot,
            polls=tracked.polls if tracked is not None else 0,
        )
        if upcoming is not None and schedule.is_due(checks, upcoming, now):
            out.append(DueFlight(leg, upcoming, tracked))
    out.sort(key=lambda f: (f.check_at, f.leg.carrier, f.leg.number, f.leg.departure_date))
    return out


def purge(conn: Connection, now: datetime) -> int:
    """Delete the flights past their retention and those no leg refers to any more."""
    expired = conn.execute(
        text("DELETE FROM app.flight_status WHERE retain_until < :now"), {"now": now}
    ).rowcount
    orphans = conn.execute(
        text(
            "DELETE FROM app.flight_status fs WHERE NOT EXISTS ("
            " SELECT 1 FROM app.itinerary_item i JOIN app.itinerary_day d ON d.id = i.day_id"
            " WHERE i.type = 'transport' AND i.transport ->> 'mode' = 'flight'"
            " AND i.transport -> 'flight' ->> 'carrier' = fs.carrier"
            " AND i.transport -> 'flight' ->> 'number' = fs.number"
            " AND d.date = fs.departure_date)"
        )
    ).rowcount
    return int(expired) + int(orphans)


def _run(
    engine: Engine,
    client: AviationstackClient,
    clock: Callable[[], datetime],
    allowed: Set[uuid.UUID],
) -> RunReport:
    now = clock()
    with engine.begin() as conn:
        purged = purge(conn, now)
        due = due_flights(conn, now, allowed)
    if not due:
        return RunReport(0, "nothing_due", purged=purged)
    problem = client.problem()
    if problem is not None:
        # Known without asking: no key, a stopped key, the provider's quota, the breaker open.
        return RunReport(len(due), "off", reason=problem, purged=purged)
    leg = due[0].leg
    failure: ProviderUnavailable | None = None
    try:
        status = client.flight_status(
            leg.carrier,
            leg.number,
            leg.departure_date,
            from_airport=leg.from_airport,
            departure_time=leg.start_time,
            departure_tz=leg.departure_tz,
        )
    except FlightBudgetExhausted:
        log.warning("flight_poller_budget_exhausted", due=len(due))
        return RunReport(len(due), "budget", reason="budget", purged=purged)
    except ProviderUnavailable as exc:
        failure = exc
    if failure is not None:
        next_at = None
        if failure.reason not in NO_CALL_REASONS:
            # The call was made and spent: this check is done, the next one is planned.
            next_at = tracking.record_attempt(engine, leg, at=clock())
        log.info("flight_poller_unavailable", reason=failure.reason, due=len(due))
        return RunReport(
            len(due), "unavailable", reason=failure.reason, purged=purged, next_check_at=next_at
        )
    fetched_at = status.fetched_at if status is not None else clock()
    stored = tracking.store_answer(
        engine, leg, status, fetched_at=fetched_at, now=clock(), polled=True
    )
    report = RunReport(
        len(due),
        "not_yet_available" if status is None else "found",
        events=stored.events,
        alerts=stored.alerts,
        purged=purged,
        next_check_at=stored.next_check_at,
    )
    # Counts only: no flight code, no trip, nothing the provider wrote.
    log.info(
        "flight_poller_checked",
        outcome=report.outcome,
        due=report.due,
        events=report.events,
        alerts=report.alerts,
    )
    return report


def run_once(
    engine: Engine,
    client: AviationstackClient,
    clock: Callable[[], datetime],
    sender: PushSender | None = None,
    *,
    allowed: Set[uuid.UUID] = frozenset(),
) -> RunReport | None:
    """One run. ``None`` when another run holds the lock: it returns at once, without waiting.

    After the provider's turn the run sends the alerts that have not gone out yet (ADR 037, step 6),
    whether this run found them or an earlier run or "Refresh now" did, so a phone is told within
    a minute and an FCM failure is tried again on the next run."""
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as lock_conn:
        got = lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar()
        if not got:
            return None
        try:
            report = _run(engine, client, clock, allowed)
            if sender is None:
                return report
            delivered = alerts.deliver_safely(engine, sender, clock, allowed=allowed)
            return replace(report, pushed=delivered.sent)
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})


class FlightPoller:
    """The task: a run every ``interval`` seconds (the first at start), until :meth:`stop`."""

    def __init__(
        self,
        engine: Engine,
        client: AviationstackClient,
        clock: Callable[[], datetime],
        *,
        interval: float = INTERVAL_SECONDS,
        sender: PushSender | None = None,
        allowed: Set[uuid.UUID] = frozenset(),
    ) -> None:
        self._engine = engine
        self._allowed = frozenset(allowed)
        self._client = client
        self._clock = clock
        self._sender = sender
        self._interval = interval
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.runs = 0
        self.last_report: RunReport | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._loop(), name="flight-poller")

    async def _loop(self) -> None:
        log.info("flight_poller_started", interval_seconds=self._interval)
        while not self._stop.is_set():
            try:
                self.last_report = await asyncio.to_thread(
                    run_once,
                    self._engine,
                    self._client,
                    self._clock,
                    self._sender,
                    allowed=self._allowed,
                )
            except Exception as exc:  # the task must outlive any one run
                # Only the class: a database or HTTP error's text can carry a URL or a query.
                log.warning("flight_poller_failed", error=type(exc).__name__)
            self.runs += 1
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=self._interval)

    async def stop(self, timeout: float = 20.0) -> None:
        """Ask the task to end and wait for the run in progress (a provider call takes at most its
        8 s timeout); cancel it if that takes longer than ``timeout``."""
        self._stop.set()
        task = self._task
        if task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except TimeoutError:
            task.cancel()
        log.info("flight_poller_stopped", runs=self.runs)
