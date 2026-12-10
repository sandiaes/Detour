"""Storing what the provider said about a flight, for the poller and for "Refresh now" alike.

Every answer goes through :func:`store_answer`, in one transaction: the snapshot replaces the last
one in ``app.flight_status``, the next check is planned from the schedule
(:mod:`detour_api.flights.schedule`), and the changes against the flight's earlier events are
written to ``app.flight_event`` (:mod:`detour_api.flights.changes`). So a refresh satisfies the
checks it overtakes, and a gate seen first by a refresh is not "assigned" again by the poller.

A scheduled call that got no answer (a timeout, an error the provider sent) is still one attempt:
:func:`record_attempt` notes it, so a failed check is not retried every minute (ADR 036 decision 9,
"one attempt per check"), and it counts against the flight's six scheduled calls.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time

from sqlalchemy import Connection, Engine, text

from detour_api.adapters.aviationstack import FlightStatus
from detour_api.flights import changes, schedule, status_cache


@dataclass(frozen=True)
class FlightLeg:
    """What status needs of a flight leg: its identity (the cache key) and its own departure."""

    item_id: uuid.UUID  # the leg (one of them, when several legs hold the flight)
    carrier: str
    number: str
    departure_date: date  # the local date of the departure: the day the leg sits on
    from_airport: str | None
    start_time: time | None
    departure_tz: str | None
    departure_at: datetime | None  # a UTC instant, worked out with zoneinfo; None if unknown
    arrival_at: datetime | None
    arrival_tz: str | None = None


@dataclass(frozen=True)
class Tracked:
    """A flight's row as the poller reads it."""

    result: str  # found, not_yet_available, pending (a call failed before any answer)
    status: FlightStatus | None
    fetched_at: datetime | None
    last_attempt_at: datetime | None
    polls: int
    next_check_at: datetime | None

    @property
    def seen(self) -> datetime | None:
        """The last time the flight was asked about, answered or not."""
        stamps = [s for s in (self.fetched_at, self.last_attempt_at) if s is not None]
        return max(stamps) if stamps else None


@dataclass(frozen=True)
class Stored:
    events: int
    alerts: int
    next_check_at: datetime | None


_LOAD = (
    "SELECT result, snapshot, fetched_at, last_attempt_at, polls, next_check_at"
    " FROM app.flight_status WHERE carrier = :c AND number = :n AND departure_date = :d"
)
_LOAD_FOR_UPDATE = _LOAD + " FOR UPDATE"


def load(
    conn: Connection, carrier: str, number: str, departure_date: date, *, lock: bool = False
) -> Tracked | None:
    row = conn.execute(
        text(_LOAD_FOR_UPDATE if lock else _LOAD),
        {"c": carrier, "n": number, "d": departure_date},
    ).first()
    if row is None:
        return None
    snapshot = None if row[1] is None else FlightStatus.model_validate(row[1])
    return Tracked(row[0], snapshot, row[2], row[3], int(row[4]), row[5])


def checks_for(leg: FlightLeg, snapshot: FlightStatus | None) -> list[datetime]:
    """The flight's checks, or none when the leg has no departure instant (no start time or no
    departure zone): such a flight is never polled."""
    if leg.departure_at is None:
        return []
    return schedule.moments(
        leg.departure_at,
        leg.arrival_at,
        snapshot,
        departure_tz=leg.departure_tz,
        arrival_tz=leg.arrival_tz,
    )


def plan_next(
    leg: FlightLeg, snapshot: FlightStatus | None, seen: datetime | None, polls: int
) -> datetime | None:
    return schedule.next_check(checks_for(leg, snapshot), seen=seen, snapshot=snapshot, polls=polls)


def _key(leg: FlightLeg) -> dict[str, object]:
    return {"c": leg.carrier, "n": leg.number, "d": leg.departure_date}


def store_answer(
    engine: Engine,
    leg: FlightLeg,
    status: FlightStatus | None,
    *,
    fetched_at: datetime,
    now: datetime,
    polled: bool,
) -> Stored:
    """Store an answer (``None``: the provider did not have the flight yet), plan the next check
    and write the events. ``polled`` counts the call among the flight's scheduled ones (the
    poller's); a refresh is not counted there, it has its own five calls."""
    with engine.begin() as conn:
        before = load(conn, leg.carrier, leg.number, leg.departure_date, lock=True)
        polls = (before.polls if before is not None else 0) + (1 if polled else 0)
        next_at = plan_next(leg, status, fetched_at, polls)
        conn.execute(
            text(
                "INSERT INTO app.flight_status (carrier, number, departure_date, result, snapshot,"
                " fetched_at, next_check_at, retain_until, polls, last_attempt_at)"
                " VALUES (:c, :n, :d, :r, CAST(:s AS jsonb), :f, :nx, :k, :p, :f)"
                " ON CONFLICT (carrier, number, departure_date) DO UPDATE SET"
                " result = EXCLUDED.result, snapshot = EXCLUDED.snapshot,"
                " fetched_at = EXCLUDED.fetched_at, next_check_at = EXCLUDED.next_check_at,"
                " retain_until = EXCLUDED.retain_until, polls = EXCLUDED.polls,"
                " last_attempt_at = EXCLUDED.last_attempt_at"
            ),
            {
                **_key(leg),
                "r": "not_yet_available" if status is None else "found",
                "s": None if status is None else status.model_dump_json(),
                "f": fetched_at,
                "nx": next_at,
                "k": status_cache.retain_until(leg.departure_date, status, leg.arrival_at),
                "p": polls,
            },
        )
        written: list[changes.Change] = []
        if status is not None and leg.departure_at is not None:
            found = changes.detect(
                changes.load_memory(conn, leg.carrier, leg.number, leg.departure_date),
                status,
                now=now,
                expected_departure=schedule.expected_departure(
                    leg.departure_at, status, leg.departure_tz
                ),
                scheduled_departure=leg.departure_at,
            )
            written = changes.write(
                conn,
                leg.carrier,
                leg.number,
                leg.departure_date,
                found,
                observed_at=status.fetched_at,
                detected_at=now,
            )
    return Stored(len(written), sum(1 for c in written if c.alert), next_at)


def record_attempt(engine: Engine, leg: FlightLeg, *, at: datetime) -> datetime | None:
    """A scheduled call was made and got no answer: it is spent. The last answer, if any, stays as
    it was; the next check is planned from ``at``. Returns that next check."""
    with engine.begin() as conn:
        before = load(conn, leg.carrier, leg.number, leg.departure_date, lock=True)
        polls = (before.polls if before is not None else 0) + 1
        snapshot = before.status if before is not None else None
        next_at = plan_next(leg, snapshot, at, polls)
        if before is None:
            conn.execute(
                text(
                    "INSERT INTO app.flight_status (carrier, number, departure_date, result,"
                    " fetched_at, next_check_at, retain_until, polls, last_attempt_at)"
                    " VALUES (:c, :n, :d, 'pending', NULL, :nx, :k, :p, :at)"
                    " ON CONFLICT (carrier, number, departure_date) DO UPDATE SET"
                    " polls = app.flight_status.polls + 1,"
                    " last_attempt_at = EXCLUDED.last_attempt_at,"
                    " next_check_at = EXCLUDED.next_check_at"
                ),
                {
                    **_key(leg),
                    "nx": next_at,
                    "k": status_cache.retain_until(leg.departure_date, None, leg.arrival_at),
                    "p": polls,
                    "at": at,
                },
            )
        else:
            conn.execute(
                text(
                    "UPDATE app.flight_status SET polls = :p, last_attempt_at = :at,"
                    " next_check_at = :nx"
                    " WHERE carrier = :c AND number = :n AND departure_date = :d"
                ),
                {**_key(leg), "p": polls, "at": at, "nx": next_at},
            )
    return next_at
