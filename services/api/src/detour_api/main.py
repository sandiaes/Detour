"""Application factory. Run with ``uvicorn detour_api.main:create_app --factory``."""

import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import OperationalError

from detour_api import __version__
from detour_api.abuse import RequestLimiter, retry_after_header
from detour_api.adapters.aviationstack import AviationstackClient
from detour_api.adapters.fcm import FcmClient, PushSender
from detour_api.adapters.github import GitHubDispatcher
from detour_api.adapters.photon import PhotonClient
from detour_api.adapters.valhalla import ValhallaClient
from detour_api.db import make_engine
from detour_api.errors import install_handlers
from detour_api.flights.background import INTERVAL_SECONDS, FlightPoller
from detour_api.images.store import ImageStore, make_file_store, make_store
from detour_api.logging import configure_logging, get_logger
from detour_api.routers import (
    changes,
    config,
    exchange,
    flights,
    health,
    images,
    installations,
    itineraries,
    people,
    regions,
    restaurants,
    search,
    timezones,
    trips,
    user_places,
)
from detour_api.settings import Settings, get_settings
from detour_api.travel.service import TravelTimeService

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _operation_id(route: APIRoute) -> str:
    return route.name


def create_app(
    settings: Settings | None = None,
    *,
    photon_transport: httpx.BaseTransport | None = None,
    wikimedia_transport: httpx.BaseTransport | None = None,
    routing_transport: httpx.BaseTransport | None = None,
    github_transport: httpx.BaseTransport | None = None,
    aviationstack_transport: httpx.BaseTransport | None = None,
    fcm_transport: httpx.BaseTransport | None = None,
    push_sender: PushSender | None = None,
    clock: Callable[[], datetime] | None = None,
    image_store: ImageStore | None = None,
    file_store: ImageStore | None = None,
    flight_poller: bool | None = None,
    flight_poller_interval: float = INTERVAL_SECONDS,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    log = get_logger("detour.api")
    # The wall clock the flight-status rules read (the 6 hours around a departure, the 15 minutes
    # of a fresh answer); tests inject a fake one.
    now: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        url = settings.sqlalchemy_url
        app.state.engine = make_engine(url) if url else None
        app.state.photon = PhotonClient(settings, app.state.engine, photon_transport)
        app.state.image_store = image_store or make_store(settings)
        app.state.file_store = file_store or make_file_store(settings)
        app.state.github = GitHubDispatcher(settings, app.state.engine, github_transport)
        app.state.aviationstack = AviationstackClient(
            settings, app.state.engine, aviationstack_transport, utcnow=now
        )
        app.state.push = push_sender or FcmClient(settings, app.state.engine, fcm_transport)
        app.state.travel_time = TravelTimeService(
            settings,
            app.state.engine,
            ValhallaClient(settings, app.state.engine, routing_transport),
        )
        log.info(
            "startup",
            version=__version__,
            environment=settings.environment,
            database="configured" if url else "not_configured",
        )
        # The flight poller (ADR 037): only with a database, a key and the switch on, and never in
        # tests unless the test asks for it (``flight_poller=True``).
        wanted = (
            flight_poller
            if flight_poller is not None
            else settings.flight_poller_enabled and settings.environment != "test"
        )
        poller: FlightPoller | None = None
        if wanted and app.state.engine is not None and app.state.aviationstack.enabled:
            poller = FlightPoller(
                app.state.engine,
                app.state.aviationstack,
                now,
                interval=flight_poller_interval,
                sender=app.state.push,
                allowed=settings.flight_status_people,
            )
            poller.start()
        app.state.flight_poller = poller
        if app.state.aviationstack.enabled and not settings.flight_status_people:
            # Anyone who registers can then spend the provider's calls (docs/security.md).
            log.warning("flight_status_open_to_every_trip")
        yield
        if poller is not None:
            await poller.stop()
        if app.state.engine is not None:
            app.state.engine.dispose()

    app = FastAPI(
        title="Detour API",
        version=__version__,
        summary="Backend for the Detour travel planner (Phase 4: planning engine v1).",
        openapi_url="/v1/openapi.json",
        docs_url="/v1/docs",
        redoc_url=None,
        generate_unique_id_function=_operation_id,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = None
    app.state.image_store = image_store
    app.state.file_store = file_store
    # Tests inject recorded Wikimedia answers here; production leaves it None (the network).
    app.state.wikimedia_transport = wikimedia_transport
    app.state.photon = PhotonClient(settings, None)
    app.state.github = GitHubDispatcher(settings, None)
    app.state.aviationstack = AviationstackClient(
        settings, None, aviationstack_transport, utcnow=now
    )
    app.state.push = push_sender or FcmClient(settings, None, fcm_transport)
    app.state.clock = now
    app.state.flight_poller = None
    app.state.travel_time = TravelTimeService(settings, None, ValhallaClient(settings, None))
    install_handlers(app)

    @app.exception_handler(OperationalError)
    async def _database_down(_: Request, __: OperationalError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": "the database is unavailable", "code": "database_unavailable"},
        )

    limiter = RequestLimiter(settings)
    app.state.limiter = limiter

    @app.middleware("http")
    async def request_limits(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        wait = limiter.check(request.method, request.url.path, request.headers.get("authorization"))
        if wait > 0:
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "too many requests; try again shortly",
                    "code": "rate_limited",
                },
                headers={"Retry-After": retry_after_header(wait)},
            )
        return await call_next(request)

    @app.middleware("http")
    async def request_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get("x-request-id", "")
        request_id = incoming if _REQUEST_ID.match(incoming) else uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("request_failed", method=request.method, path=request.url.path)
            raise
        response.headers["X-Request-ID"] = request_id
        # Path only: query strings and headers can carry secrets and are never logged.
        log.info(
            "request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return response

    app.include_router(health.router)
    app.include_router(config.router)
    app.include_router(installations.router)
    app.include_router(people.router)
    app.include_router(regions.router)
    app.include_router(images.router)
    app.include_router(search.router)
    app.include_router(timezones.router)
    app.include_router(exchange.router)
    app.include_router(trips.router)
    app.include_router(flights.router)
    app.include_router(itineraries.router)
    app.include_router(changes.router)
    app.include_router(restaurants.router)
    app.include_router(user_places.router)
    return app
