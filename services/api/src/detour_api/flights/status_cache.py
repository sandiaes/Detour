"""The flight-status cache, ``app.flight_status`` (ADR 036, decisions 5 and 7).

One row per flight: the key is (airline code, number, the flight's local departure date), however
many trips or people hold it, so a partner's copy of the same flight costs no call. A row holds
the parsed :class:`FlightStatus` (never the raw response), or records that the provider did not
have the flight yet (``None``), together with when it was fetched, when the poller should look
again (``next_check_at``, ADR 037) and when the row is deleted (``retain_until``). A ``pending``
row (migration ``0031``) is the poller's note of a failed call for a flight never answered: it
reads as nothing cached.

Reading never calls the provider. The table has no foreign key into ``geo`` or into a trip.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import Engine, text

from detour_api.adapters.aviationstack import FlightStatus

RETAIN_AFTER_ARRIVAL = timedelta(days=7)


@dataclass(frozen=True)
class CachedStatus:
    carrier: str
    number: str
    departure_date: date
    status: FlightStatus | None  # None: the provider did not have the flight at fetched_at
    fetched_at: datetime
    next_check_at: datetime | None
    retain_until: datetime


def retain_until(
    departure_date: date, status: FlightStatus | None, arrival_at: datetime | None = None
) -> datetime:
    """Seven days after the flight's scheduled arrival (ADR 036, decision 7): the leg's own
    arrival instant when the caller has it, else the provider's scheduled arrival, else the end of
    the day after the departure date (a flight lands within 24 hours of leaving)."""
    if arrival_at is None and status is not None and status.arrival.scheduled is not None:
        parsed = datetime.fromisoformat(status.arrival.scheduled)
        if parsed.tzinfo is not None:
            arrival_at = parsed
    if arrival_at is None:
        arrival_at = datetime.combine(departure_date + timedelta(days=2), time.min, tzinfo=UTC)
    return arrival_at.astimezone(UTC) + RETAIN_AFTER_ARRIVAL


def get(engine: Engine, carrier: str, number: str, departure_date: date) -> CachedStatus | None:
    with engine.begin() as conn:
        row = conn.execute(
            text(
                "SELECT snapshot, fetched_at, next_check_at, retain_until FROM app.flight_status"
                " WHERE carrier = :c AND number = :n AND departure_date = :d"
                # A pending row is a call that failed before any answer: nothing is known yet.
                " AND result <> 'pending'"
            ),
            {"c": carrier, "n": number, "d": departure_date},
        ).first()
    if row is None:
        return None
    snapshot = None if row[0] is None else FlightStatus.model_validate(row[0])
    return CachedStatus(carrier, number, departure_date, snapshot, row[1], row[2], row[3])


def put(
    engine: Engine,
    carrier: str,
    number: str,
    departure_date: date,
    status: FlightStatus | None,
    *,
    fetched_at: datetime,
    next_check_at: datetime | None,
    retain: datetime | None = None,
) -> None:
    """Store the latest answer for a flight, replacing the one before."""
    keep_until = retain if retain is not None else retain_until(departure_date, status)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app.flight_status (carrier, number, departure_date, result, snapshot,"
                " fetched_at, next_check_at, retain_until)"
                " VALUES (:c, :n, :d, :r, CAST(:s AS jsonb), :f, :nx, :k)"
                " ON CONFLICT (carrier, number, departure_date) DO UPDATE SET"
                " result = EXCLUDED.result, snapshot = EXCLUDED.snapshot,"
                " fetched_at = EXCLUDED.fetched_at, next_check_at = EXCLUDED.next_check_at,"
                " retain_until = EXCLUDED.retain_until"
            ),
            {
                "c": carrier,
                "n": number,
                "d": departure_date,
                "r": "not_yet_available" if status is None else "found",
                "s": None if status is None else status.model_dump_json(),
                "f": fetched_at,
                "nx": next_check_at,
                "k": keep_until,
            },
        )


def set_next_check(
    engine: Engine, carrier: str, number: str, departure_date: date, next_check_at: datetime | None
) -> bool:
    """Move (or drop, with ``None``) a cached flight's next check. False if it is not cached."""
    with engine.begin() as conn:
        result = conn.execute(
            text(
                "UPDATE app.flight_status SET next_check_at = :nx"
                " WHERE carrier = :c AND number = :n AND departure_date = :d"
            ),
            {"c": carrier, "n": number, "d": departure_date, "nx": next_check_at},
        )
    return result.rowcount == 1


def purge_expired(engine: Engine) -> int:
    """Delete the rows whose retention is over; returns how many."""
    with engine.begin() as conn:
        result = conn.execute(text("DELETE FROM app.flight_status WHERE retain_until < now()"))
    return result.rowcount
