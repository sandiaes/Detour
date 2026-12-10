"""When a flight is looked at again (ADR 036 decision 8, ADR 037 decision 1): pure functions.

The six checks of one flight, from the leg's own departure and arrival, then from the provider's
estimates once it has given some:

=====================================  ===========================================
When                                   Why
=====================================  ===========================================
3 h before departure                   the flight exists, terminal, first delay
90 min before                          gate (often assigned around now)
40 min before                          gate change, delay
10 min before                          last gate change, boarding delay
20 min after the expected departure    departed, or still delayed
15 min after the expected arrival      landed, arrival gate and belt
=====================================  ===========================================

A check is **satisfied by any answer at or after its moment**, whoever asked (the poller or
"Refresh now"). So the next check is simply the first moment later than the last time the flight
was asked about, and the moments are recomputed from the latest estimates on every run:

* after a pause (a restart, the server asleep) every overdue check is satisfied by **one** call;
* a delay moves the checks still to come, so the gate is looked at again before the new departure;
* a flight never costs more than :data:`MAX_POLLS` scheduled calls, however its estimates move,
  which is the six calls the budget of ADR 036 was worked out on;
* a flight found cancelled or landed is not looked at again;
* a flight whose last check is more than :data:`GIVE_UP_AFTER` past is history: it is not caught up.

Times the provider gave are used only when the snapshot's time basis is known (ADR 036 decision
12). Otherwise the provider's delay in minutes, which needs no basis, moves the leg's own times.
Nothing here is shown to anyone: it only decides when to ask.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from detour_api.adapters.aviationstack import EndStatus, FlightStatus, TimeBasis
from detour_api.flights.times import zone

BEFORE_DEPARTURE: tuple[timedelta, ...] = (
    timedelta(hours=3),
    timedelta(minutes=90),
    timedelta(minutes=40),
    timedelta(minutes=10),
)
AFTER_DEPARTURE = timedelta(minutes=20)
AFTER_ARRIVAL = timedelta(minutes=15)
# The schedule has six checks; ADR 036 counted the budget on six calls a flight.
MAX_POLLS = 6
# A check more than this far past is not caught up: the flight is over.
GIVE_UP_AFTER = timedelta(hours=6)
# Statuses after which nothing more is asked (ADR 036 decision 8).
FINISHED = frozenset({"cancelled", "landed"})


def provider_instant(stamp: str | None, basis: TimeBasis, tz: str | None) -> datetime | None:
    """A provider time as an instant, only when its clock is known: ``utc`` reads the instant as
    given, ``local`` reads its clock digits on the wall of ``tz``. ``None`` otherwise."""
    if stamp is None or basis == "unknown":
        return None
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if basis == "utc":
        return parsed.astimezone(UTC) if parsed.tzinfo is not None else None
    wall = zone(tz)
    if wall is None:
        return None
    return parsed.replace(tzinfo=wall).astimezone(UTC)


def _provider_end(end: EndStatus, basis: TimeBasis, tz: str | None) -> datetime | None:
    for stamp in (end.actual, end.estimated):
        found = provider_instant(stamp, basis, tz)
        if found is not None:
            return found
    return None


def expected_departure(
    departure_at: datetime, snapshot: FlightStatus | None, departure_tz: str | None = None
) -> datetime:
    """When the flight leaves, as best known: the provider's actual or estimated departure when
    its clock is known, else the leg's departure moved by the provider's delay, else the leg's."""
    if snapshot is None:
        return departure_at
    tz = departure_tz or snapshot.departure.timezone
    found = _provider_end(snapshot.departure, snapshot.time_basis, tz)
    if found is not None:
        return found
    delay = snapshot.departure.delay_minutes
    return departure_at + timedelta(minutes=delay) if delay is not None else departure_at


def expected_arrival(
    departure_at: datetime,
    arrival_at: datetime | None,
    snapshot: FlightStatus | None,
    arrival_tz: str | None = None,
) -> datetime | None:
    """When the flight lands, as best known, or ``None`` when neither the leg (no length or no
    arrival zone) nor the provider (no known clock) says."""
    if snapshot is not None:
        tz = arrival_tz or snapshot.arrival.timezone
        found = _provider_end(snapshot.arrival, snapshot.time_basis, tz)
        if found is not None:
            return found
    if arrival_at is None:
        if snapshot is None:
            return None
        return provider_instant(
            snapshot.arrival.scheduled, snapshot.time_basis, arrival_tz or snapshot.arrival.timezone
        )
    if snapshot is None:
        return arrival_at
    delay = snapshot.arrival.delay_minutes
    if delay is None:
        delay = snapshot.departure.delay_minutes
    return arrival_at + timedelta(minutes=delay) if delay is not None else arrival_at


def moments(
    departure_at: datetime,
    arrival_at: datetime | None,
    snapshot: FlightStatus | None,
    *,
    departure_tz: str | None = None,
    arrival_tz: str | None = None,
) -> list[datetime]:
    """The checks of one flight, in time order. Without a known arrival there are five."""
    leaves = expected_departure(departure_at, snapshot, departure_tz)
    out = [leaves - before for before in BEFORE_DEPARTURE]
    out.append(leaves + AFTER_DEPARTURE)
    lands = expected_arrival(departure_at, arrival_at, snapshot, arrival_tz)
    if lands is not None:
        out.append(lands + AFTER_ARRIVAL)
    return sorted(out)


def next_check(
    checks: Sequence[datetime],
    *,
    seen: datetime | None,
    snapshot: FlightStatus | None,
    polls: int,
) -> datetime | None:
    """The moment of the first check not yet satisfied, or ``None`` when the flight needs no more:
    it is cancelled or landed, its scheduled calls are spent, or every check is behind ``seen``
    (the last time it was asked about, answered or not)."""
    if snapshot is not None and snapshot.status in FINISHED:
        return None
    if polls >= MAX_POLLS:
        return None
    for moment in checks:
        if seen is None or moment > seen:
            return moment
    return None


def is_due(checks: Sequence[datetime], upcoming: datetime | None, now: datetime) -> bool:
    """Whether a call should be made now: a check has come, and the flight is not over."""
    if upcoming is None or upcoming > now or not checks:
        return False
    return now <= checks[-1] + GIVE_UP_AFTER
