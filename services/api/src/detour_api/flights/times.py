"""A flight's instants and its end on the plan, worked out with ``zoneinfo`` (ADR 035).

Every time in a plan is a local clock time. A flight carries the time zone of each end, so the
departure and arrival instants (UTC) follow from the day's date, the start time and the length,
which is the real elapsed time. All functions return ``None`` when a value they need is missing:
nothing is guessed (hard constraint 5).

A departure time that falls in a spring-forward gap, or twice in an autumn fall-back hour, is read
as the first of the two (``fold=0``), the way ``zoneinfo`` reads it.
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from detour_api.models.trips import TransportInfo

MAX_FLIGHT_MINUTES = 1440


def zone(name: str | None) -> ZoneInfo | None:
    if name is None:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def is_zone_name(name: str) -> bool:
    return zone(name) is not None


def departure_instant(day: date | None, start: time | None, dep_tz: str | None) -> datetime | None:
    """The departure as a UTC instant."""
    tz = zone(dep_tz)
    if day is None or start is None or tz is None:
        return None
    local = datetime.combine(day, start.replace(second=0, microsecond=0), tzinfo=tz)
    return local.astimezone(UTC)


def arrival_instant(departure: datetime | None, minutes: int | None) -> datetime | None:
    if departure is None or minutes is None:
        return None
    return departure + timedelta(minutes=minutes)


def arrival_local(arrival: datetime | None, arr_tz: str | None) -> datetime | None:
    """The arrival as the clock on the wall at the arrival airport (a naive datetime)."""
    tz = zone(arr_tz)
    if arrival is None or tz is None:
        return None
    return arrival.astimezone(tz).replace(tzinfo=None)


def minutes_to_arrival_clock(
    day: date | None,
    start: time | None,
    dep_tz: str | None,
    arr_tz: str | None,
    arrival_clock: time,
) -> int | None:
    """Elapsed minutes from the departure to the next time the arrival airport's clock shows
    ``arrival_clock`` (strictly after the departure), so a flight that lands before the clock it
    left on, or on the next day, still gets its real length. None without both zones, the day and
    the start; a flight longer than a day is entered by its length instead."""
    dep = departure_instant(day, start, dep_tz)
    tz = zone(arr_tz)
    if dep is None or tz is None:
        return None
    local = dep.astimezone(tz)
    for add in (0, 1, 2):
        candidate = datetime.combine(
            local.date() + timedelta(days=add), arrival_clock.replace(second=0, microsecond=0), tz
        )
        if candidate.astimezone(UTC) > dep:
            return int((candidate.astimezone(UTC) - dep).total_seconds() // 60)
    return None


def plan_end(
    day: date | None,
    start: time | None,
    minutes: int | None,
    dep_tz: str | None,
    arr_tz: str | None,
) -> tuple[bool, time | None]:
    """The end of a flight on the plan (ADR 035 decision 5): the arrival clock in the arrival
    zone, because the stops after a flight happen in the new city's time.

    Returns ``(applies, end)``. ``applies`` is False when either zone, the day, the start or the
    length is missing: the caller then uses start + length, as for any leg. When it applies, ``end``
    is None if the flight arrives on a later local date, or on the same date at a clock time that is
    not later than the departure's (it crossed the date line westward): the leg then takes the rest
    of its day, like ADR 032's night train."""
    if day is None or start is None or minutes is None or dep_tz is None or arr_tz is None:
        return False, None
    dep = departure_instant(day, start, dep_tz)
    local = arrival_local(arrival_instant(dep, minutes), arr_tz)
    if local is None:
        return False, None
    clock = start.replace(second=0, microsecond=0)
    if local.date() == day and local.time() > clock:
        return True, local.time()
    return True, None


def annotate(
    info: TransportInfo, day: date | None, start: time | None, minutes: int | None
) -> TransportInfo:
    """``info`` with the flight's read-only values filled in (``departure_at``, ``arrival_at``,
    ``arrival_time``, ``arrival_date``); anything else is returned as it is."""
    flight = info.flight
    if flight is None:
        return info
    dep = departure_instant(day, start, flight.departure_tz)
    arr = arrival_instant(dep, minutes)
    local = arrival_local(arr, flight.arrival_tz)
    return info.model_copy(
        update={
            "flight": flight.model_copy(
                update={
                    "departure_at": dep,
                    "arrival_at": arr,
                    "arrival_time": None if local is None else local.time(),
                    "arrival_date": None if local is None else local.date(),
                }
            )
        }
    )
