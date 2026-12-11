"""Flight status on read (ADR 036, step 4): pull, no push. The poller is ``background.py``.

* :func:`load_leg` finds a flight leg of a trip the caller is a member of.
* :func:`read_status` answers from the cache and never calls the provider: it makes one database
  read for the cache and one for the budget, so a trip screen never waits on aviationstack.
* :func:`refresh_status` is "Refresh now": one synchronous provider call for one flight, under a
  transaction-scoped advisory lock per flight so two phones pressing it together cause one call
  (the second finds the first one's fresh answer and returns it).

The rules of when a refresh is allowed are in one place, :func:`refresh_block` and the constants
above it, and the same code decides the ``refreshable`` flag of a read and the refusal of a
refresh, so the button and the endpoint never disagree.
"""

import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta

import structlog
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import OperationalError

from detour_api.adapters.aviationstack import (
    PROVIDER,
    AviationstackClient,
    FlightBudgetExhausted,
    ProviderUnavailable,
)
from detour_api.adapters.budget import window_resume_date
from detour_api.errors import ApiError, invalid, not_found
from detour_api.flights import status_cache, tracking
from detour_api.flights import times as flight_times
from detour_api.flights.tracking import FlightLeg
from detour_api.models.flights import FlightStatusView
from detour_api.models.trips import TransportInfo
from detour_api.repo import trips
from detour_api.settings import Settings

log = structlog.get_logger("detour.flight_status")

# "Refresh now" is for the hours around a departure only (the plan, step 4): the Free plan's few
# calls are not spent on a flight days away, whose answer would not be there yet, nor on one long
# past. Six hours on either side of the departure.
REFRESH_WINDOW = timedelta(hours=6)
# A cached answer younger than this is shown as it is: asking again would only spend the budget.
MIN_REFRESH_AGE = timedelta(minutes=15)
# ADR 036, decision 11: a value this long past the check that should have replaced it is "last
# known", not "updated". The poller (step 5) and a refresh set ``next_check_at`` from the schedule.
STALE_AFTER = timedelta(minutes=30)
# How long a second phone waits for the first one's call to finish (the provider's timeout is 8 s).
LOCK_WAIT = "12s"
_LOCK_NOT_AVAILABLE = "55P03"


def load_leg(
    conn: Connection, person_id: uuid.UUID, trip_id: uuid.UUID, item_id: uuid.UUID
) -> FlightLeg:
    """The flight leg ``item_id`` of the trip, for a member of it. 404 for a trip the caller is
    not on, an item that is not in the trip and one that is not a flight; 422 ``flight_incomplete``
    for a flight without its airline code, number or a dated day, which cannot be looked up."""
    trips.require_trip(conn, person_id, trip_id)
    row = conn.execute(
        text(
            "SELECT i.start_time, i.duration_minutes, i.transport, d.date AS day_date"
            " FROM app.itinerary_item i"
            " JOIN app.itinerary_day d ON d.id = i.day_id"
            " JOIN app.itinerary it ON it.id = d.itinerary_id"
            " WHERE i.id = :i AND it.trip_id = :t AND i.type = 'transport'"
        ),
        {"i": item_id, "t": trip_id},
    ).first()
    if row is None or row.transport is None or row.transport.get("mode") != "flight":
        raise not_found("flight")
    info = flight_times.annotate(
        TransportInfo(**row.transport), row.day_date, row.start_time, row.duration_minutes
    )
    flight = info.flight
    if flight is None or flight.carrier is None or flight.number is None or row.day_date is None:
        raise invalid(
            "flight_incomplete",
            "a flight needs its airline code, its number and a day with a date to have a status",
        )
    return FlightLeg(
        item_id=item_id,
        carrier=flight.carrier,
        number=flight.number,
        departure_date=row.day_date,
        from_airport=flight.from_airport,
        start_time=row.start_time,
        departure_tz=flight.departure_tz,
        departure_at=flight.departure_at,
        arrival_at=flight.arrival_at,
        arrival_tz=flight.arrival_tz,
    )


def refresh_block(leg: FlightLeg, now: datetime) -> str | None:
    """Why the time alone forbids a refresh: ``no_departure`` (the leg has no start time or
    departure zone, so the hours around it are unknown), ``too_early`` or ``too_late``."""
    if leg.departure_at is None:
        return "no_departure"
    if now < leg.departure_at - REFRESH_WINDOW:
        return "too_early"
    if now > leg.departure_at + REFRESH_WINDOW:
        return "too_late"
    return None


def _is_fresh(cached: status_cache.CachedStatus | None, now: datetime) -> bool:
    return cached is not None and now - cached.fetched_at <= MIN_REFRESH_AGE


def _resume(engine: Engine, settings: Settings) -> date | None:
    """The first day a "Refresh now" may be made again, by the budget alone (it may use the
    poller's share and the five calls kept for it), or ``None`` while one is allowed."""
    return window_resume_date(
        engine,
        PROVIDER,
        window_cap=settings.aviationstack_monthly_budget + settings.aviationstack_refresh_reserve,
        daily_budget=settings.aviationstack_daily_budget,
    )


def _view(
    leg: FlightLeg,
    cached: status_cache.CachedStatus | None,
    now: datetime,
    *,
    resume: date | None,
    problem: str | None,
) -> FlightStatusView:
    snapshot = None if cached is None else cached.status
    state = "not_fetched" if cached is None else ("found" if snapshot else "not_yet_available")
    stale = (
        cached is not None
        and cached.next_check_at is not None
        and now > cached.next_check_at + STALE_AFTER
    )
    refreshable = (
        refresh_block(leg, now) is None
        and not _is_fresh(cached, now)
        and resume is None
        and problem is None
    )
    return FlightStatusView.model_validate(
        {
            "item_id": leg.item_id,
            "state": state,
            "snapshot": snapshot,
            "fetched_at": None if cached is None else cached.fetched_at,
            "stale": stale,
            "refreshable": refreshable,
            "budget_exhausted_until": resume,
            "provider_problem": problem,
        }
    )


def read_status(
    engine: Engine,
    settings: Settings,
    client: AviationstackClient,
    leg: FlightLeg,
    now: datetime,
    *,
    allowed: bool = True,
) -> FlightStatusView:
    """The cached status at once. No call to the provider is made, whatever the cache holds.

    A trip that may not use flight status (``allowed`` false, ``flights/access.py``) reads as not
    set up, and the shared cache is not looked at: it would tell a stranger that someone on this
    server holds the flight."""
    if not allowed:
        return _view(leg, None, now, resume=None, problem="not_set_up")
    cached = status_cache.get(engine, leg.carrier, leg.number, leg.departure_date)
    problem = client.problem()
    # With no key there is no budget to speak of; do not read the counter for nothing.
    resume = None if problem == "not_set_up" else _resume(engine, settings)
    return _view(leg, cached, now, resume=resume, problem=problem)


def _unavailable(reason: str, retry_after: float | None = None) -> ApiError:
    reason = "not_set_up" if reason == "disabled" else reason
    extra: dict[str, object] = {"reason": reason}
    if retry_after is not None:
        extra["retry_after_seconds"] = max(1, round(retry_after))
    return ApiError(
        503, "flight_status_unavailable", "flight status is not available right now", extra
    )


def refresh_status(
    engine: Engine,
    settings: Settings,
    client: AviationstackClient,
    leg: FlightLeg,
    clock: Callable[[], datetime],
    *,
    allowed: bool = True,
) -> FlightStatusView:
    """One call to the provider for this flight, then the cache holds its answer.

    409 ``refresh_not_allowed`` (``reason``: ``too_early``, ``too_late``, ``no_departure``) outside
    the hours around the departure; 409 ``flight_budget_exhausted`` when the rolling 31 days or the
    day's calls are spent; 503 ``flight_status_unavailable`` (``reason``: see
    :class:`~detour_api.models.flights.FlightStatusErrorBody`) when the provider cannot be asked,
    in which case the cache is left as it was. A cache younger than 15 minutes is returned without
    a call: that is also what the second of two phones gets. A trip that may not use flight status
    (``allowed`` false) gets 503 ``flight_status_unavailable`` with ``reason`` ``not_set_up``, as
    on a server with no key, before anything else is looked at.
    """
    if not allowed:
        raise _unavailable("not_set_up")
    blocked = refresh_block(leg, clock())
    if blocked is not None:
        raise ApiError(
            409,
            "refresh_not_allowed",
            "a flight can be refreshed only within 6 hours of its departure",
            {"reason": blocked},
        )
    key = f"flight-status:{leg.carrier}{leg.number}:{leg.departure_date.isoformat()}"
    with engine.begin() as lock_conn:
        # The lock lasts as long as this transaction, which holds nothing else: the call below
        # and the cache use their own connections. A crash or a timeout frees it.
        lock_conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'"))
        waited_out = False
        try:
            lock_conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": key})
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) != _LOCK_NOT_AVAILABLE:
                raise
            waited_out = True
        if waited_out:  # outside the ``except``: nothing of the database's message stays attached
            raise _unavailable("busy", 5)
        now = clock()
        cached = status_cache.get(engine, leg.carrier, leg.number, leg.departure_date)
        if _is_fresh(cached, now):
            # Someone (the first of two phones) has just asked: that answer is the answer.
            return read_status(engine, settings, client, leg, now)
        try:
            status = client.flight_status(
                leg.carrier,
                leg.number,
                leg.departure_date,
                from_airport=leg.from_airport,
                departure_time=leg.start_time,
                departure_tz=leg.departure_tz,
                refresh=True,
            )
        except FlightBudgetExhausted:
            resume = _resume(engine, settings)
            extra: dict[str, object] = {}
            if resume is not None:
                extra["budget_exhausted_until"] = resume.isoformat()
            raise ApiError(
                409,
                "flight_budget_exhausted",
                "the flight-status budget is spent for now",
                extra,
            ) from None
        except ProviderUnavailable as exc:
            raise _unavailable(exc.reason, exc.retry_after) from None
        fetched_at = status.fetched_at if status is not None else clock()
        # The same storage as the poller's: the answer satisfies the checks it overtakes (the
        # next one is planned from it), and its changes are recorded as events (ADR 037).
        stored = tracking.store_answer(
            engine, leg, status, fetched_at=fetched_at, now=clock(), polled=False
        )
        log.info("flight_status_refreshed", found=status is not None, events=stored.events)
    return read_status(engine, settings, client, leg, clock())
