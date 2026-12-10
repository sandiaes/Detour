"""Flight status on read (ADR 036, step 4): the cached snapshot of a flight leg, and "Refresh now".

Both are authorised like every trip read (membership, ADR 034). The first never calls the
provider. The second makes at most one call, for one flight, under an advisory lock.
"""

import uuid

from fastapi import APIRouter, BackgroundTasks, Request
from sqlalchemy import Engine

from detour_api.deps import SessionDep, SettingsDep
from detour_api.errors import ApiError
from detour_api.flights import alerts, service
from detour_api.models.flights import FlightStatusErrorBody, FlightStatusView
from detour_api.routers.responses import ERRORS, Responses

router = APIRouter(prefix="/v1/trips", tags=["flights"])

REFRESH_ERRORS: Responses = {
    **ERRORS,
    409: {"model": FlightStatusErrorBody},
    503: {"model": FlightStatusErrorBody},
}


def _engine(request: Request) -> Engine:
    engine: Engine | None = request.app.state.engine
    if engine is None:
        raise ApiError(503, "database_unavailable", "the database is not configured")
    return engine


@router.get(
    "/{trip_id}/flights/{item_id}/status",
    summary="The cached status of a flight leg, at once: it never waits on the provider. "
    "404 for a leg that is not a flight of this trip; 422 flight_incomplete without an airline "
    "code, a number and a dated day.",
    responses=ERRORS,
)
def get_flight_status(
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
    trip_id: uuid.UUID,
    item_id: uuid.UUID,
) -> FlightStatusView:
    with session.tx() as conn:
        leg = service.load_leg(conn, session.person_id, trip_id, item_id)
    return service.read_status(
        _engine(request), settings, request.app.state.aviationstack, leg, request.app.state.clock()
    )


@router.post(
    "/{trip_id}/flights/{item_id}/status/refresh",
    summary="Ask the provider once for this flight (Refresh now), then answer as the read does. "
    "Within 6 hours of the departure only (409 refresh_not_allowed); a cache younger than 15 "
    "minutes is returned without a call; 409 flight_budget_exhausted; 503 "
    "flight_status_unavailable with a reason.",
    responses=REFRESH_ERRORS,
)
def refresh_flight_status(
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
    background: BackgroundTasks,
    trip_id: uuid.UUID,
    item_id: uuid.UUID,
) -> FlightStatusView:
    with session.tx() as conn:
        leg = service.load_leg(conn, session.person_id, trip_id, item_id)
    engine = _engine(request)
    # The transaction of the read is over: nothing is held while the provider is asked.
    view = service.refresh_status(
        engine,
        settings,
        request.app.state.aviationstack,
        leg,
        request.app.state.clock,
    )
    # A change this refresh saw is an alert for the people on the flight (ADR 037): sent after the
    # answer, so the phone waits for nothing. The poller's sweep would send it within a minute too.
    background.add_task(
        alerts.deliver_safely, engine, request.app.state.push, request.app.state.clock
    )
    return view
