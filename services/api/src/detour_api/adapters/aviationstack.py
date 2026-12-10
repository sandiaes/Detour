"""aviationstack adapter: the status of a flight the user has entered (ADR 036).

Only the backend calls it, only for a flight the user typed into a leg (ADR 035), and never from a
test, CI or the app: tests inject a transport that serves the recorded fixtures. It provides what
architecture section 6 requires of every provider:

* an identifying User-Agent (configuration),
* a timeout (8 s),
* a budget that is reserved *before* the call, in ``app.provider_usage``: at most 95 calls for the
  poller and 100 with "Refresh now" in any rolling 31 days, and 20 a day (``adapters/budget.py``),
* politeness: one call in flight, at least 60 s between calls, one attempt per check, and the
  circuit breaker of ``adapters/ratelimit.py`` after a failure,
* a fallback: any failure is a :class:`ProviderUnavailable` carrying a short reason; the caller
  keeps the last cached value (``flights/status_cache.py``) and the app says what is down.

What leaves the server is the flight code and, when known, the departure airport code (decision
13). The key travels in the query string, so nothing here ever logs a URL, a message from the
provider or an exception's text, and ``logging.py`` redacts ``access_key=`` as well.

The parser is a set of pure functions, tested against ``tests/fixtures/aviationstack/``. It keeps
only the fields of decision 5: anything the provider does not give, or gives in a shape the parser
does not recognise, stays ``None`` and is shown as "not known yet" (hard constraint 5).
"""

import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from datetime import time as dtime
from typing import Any, Literal, NoReturn

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from detour_api.adapters.budget import reserve_call_window
from detour_api.adapters.ratelimit import CircuitBreaker
from detour_api.flights.times import departure_instant, is_zone_name
from detour_api.models.trips import AIRPORT, CARRIER, FLIGHT_NUMBER
from detour_api.settings import Settings

log = structlog.get_logger("detour.aviationstack")

PROVIDER = "aviationstack"
SOURCE_NAME = "aviationstack"

FlightState = Literal[
    "scheduled", "active", "landed", "cancelled", "incident", "diverted", "unknown"
]
TimeBasis = Literal["local", "utc", "unknown"]

# The provider's ``flight_status`` values (OpenAPI 1.0.1, read 2026-12-09). Anything else is
# "unknown": the words never claim more than the provider gave (ADR 036, decision 6).
_STATES: frozenset[str] = frozenset(
    {"scheduled", "active", "landed", "cancelled", "incident", "diverted"}
)

# Terminal, gate and belt are "limited to 4 characters by the upstream flight data provider"; a
# value far longer than that is not what the documentation describes, so it is not kept.
MAX_PLACE_LENGTH = 12
MAX_DELAY_MINUTES = 7 * 24 * 60

# Error codes (decision 10). Only these, never the provider's message, are acted on or logged.
QUOTA_CODES = frozenset(
    {"usage_limit_reached", "daily_usage_limit_reached", "fair_use_limit_reached"}
)
RATE_LIMIT_CODES = frozenset({"rate_limit_reached"})
CREDENTIAL_CODES = frozenset(
    {
        "invalid_access_key",
        "missing_access_key",
        "inactive_user",
        "account_on_hold",
        "function_access_restricted",
        "https_access_restricted",
        "api_access_blocked",
    }
)
QUOTA_PAUSE_SECONDS = 24 * 3600.0
RATE_LIMIT_PAUSE_SECONDS = 300.0
_CODE_SHAPE = re.compile(r"^[a-z0-9_]{1,60}$")


class ProviderUnavailable(Exception):
    """No answer could be had. ``reason`` is a short word the caller may show or store; ``code`` is
    the provider's own error code when it gave a well-formed one. The message carries neither a
    URL nor anything the provider wrote."""

    def __init__(self, reason: str, *, code: str | None = None, retry_after: float | None = None):
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.retry_after = retry_after


class FlightBudgetExhausted(ProviderUnavailable):
    """The rolling 31-day cap or the daily ceiling is reached: no call was made."""

    def __init__(self) -> None:
        super().__init__("budget")


# -- the snapshot --------------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EndStatus(_Strict):
    """One end of the flight as the provider reports it. The ``scheduled``, ``estimated`` and
    ``actual`` strings are kept exactly as received (ISO 8601); what clock they are on is the
    snapshot's ``time_basis``, never assumed here."""

    terminal: str | None = None
    gate: str | None = None
    delay_minutes: int | None = None
    scheduled: str | None = None
    estimated: str | None = None
    actual: str | None = None
    timezone: str | None = None

    @field_validator("scheduled", "estimated", "actual")
    @classmethod
    def _iso(cls, value: str | None) -> str | None:
        if value is not None:
            datetime.fromisoformat(value)  # ValueError: not a time we can read
        return value

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value is not None and not is_zone_name(value):
            raise ValueError("not an IANA zone")
        return value


class DepartureStatus(EndStatus):
    pass


class ArrivalStatus(EndStatus):
    baggage: str | None = None


class FlightStatus(_Strict):
    """The parsed snapshot of ADR 036, decision 5. Nothing else of the response is kept: no raw
    body, no live position, no aircraft, no airline name."""

    status: FlightState
    departure: DepartureStatus
    arrival: ArrivalStatus
    time_basis: TimeBasis = "unknown"
    fetched_at: datetime
    source: Literal["aviationstack"] = "aviationstack"

    @field_validator("fetched_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("fetched_at needs a time zone")
        return value


# -- parsing -------------------------------------------------------------------------------------


def _place(value: Any) -> str | None:
    """A terminal, gate or belt: a short non-empty string (a bare number is read as its digits)."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if 0 < len(value) <= MAX_PLACE_LENGTH else None


def _delay(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    minutes = int(value)
    return minutes if abs(minutes) <= MAX_DELAY_MINUTES else None


def _stamp(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return value.strip()


def _zone(value: Any) -> str | None:
    return value if isinstance(value, str) and is_zone_name(value) else None


def _end(block: Any) -> dict[str, Any]:
    block = block if isinstance(block, dict) else {}
    return {
        "terminal": _place(block.get("terminal")),
        "gate": _place(block.get("gate")),
        "delay_minutes": _delay(block.get("delay")),
        "scheduled": _stamp(block.get("scheduled")),
        "estimated": _stamp(block.get("estimated")),
        "actual": _stamp(block.get("actual")),
        "timezone": _zone(block.get("timezone")),
    }


def time_basis(
    scheduled: str | None, day: date | None, start: dtime | None, tz: str | None
) -> TimeBasis:
    """Which clock the provider's times are on, found by comparing its scheduled departure with
    the user's own (ADR 036, decision 12): ``local`` if the clock digits are the user's local
    departure time, ``utc`` if the instant is the user's departure converted to UTC, otherwise
    ``unknown``. Without the user's date, time and zone it is ``unknown``: nothing is guessed."""
    instant = departure_instant(day, start, tz)
    if scheduled is None or day is None or start is None or instant is None:
        return "unknown"
    provided = datetime.fromisoformat(scheduled).replace(second=0, microsecond=0)
    wall = datetime.combine(day, start.replace(second=0, microsecond=0))
    if provided.replace(tzinfo=None) == wall:
        return "local"
    if provided.tzinfo is not None and provided == instant:
        return "utc"
    return "unknown"


def parse_record(
    record: dict[str, Any],
    fetched_at: datetime,
    *,
    day: date | None = None,
    departure_time: dtime | None = None,
    departure_tz: str | None = None,
) -> FlightStatus:
    """One flight record of ``GET /v1/flights`` as a :class:`FlightStatus`."""
    status = record.get("flight_status")
    departure = _end(record.get("departure"))
    arrival = _end(record.get("arrival"))
    arrival_block = record.get("arrival")
    baggage = _place(arrival_block.get("baggage")) if isinstance(arrival_block, dict) else None
    return FlightStatus(
        status=status if isinstance(status, str) and status in _STATES else "unknown",
        departure=DepartureStatus(**departure),
        arrival=ArrivalStatus(**arrival, baggage=baggage),
        time_basis=time_basis(departure["scheduled"], day, departure_time, departure_tz),
        fetched_at=fetched_at,
    )


def _flight_block(record: dict[str, Any]) -> dict[str, Any]:
    block = record.get("flight")
    return block if isinstance(block, dict) else {}


def _iata(value: Any) -> str | None:
    return value.strip().upper() if isinstance(value, str) and value.strip() else None


def _order(record: dict[str, Any]) -> tuple[bool, str, str, str]:
    """Not a codeshare first, then by ``flight.iata`` (ADR 036, decision 4); two records still tied
    (the same flight leaving two airports without a From airport to tell them apart) are ordered by
    departure airport and scheduled time, so the choice never depends on the answer's order."""
    block = _flight_block(record)
    departure = record.get("departure")
    departure = departure if isinstance(departure, dict) else {}
    return (
        block.get("codeshared") is not None,
        _iata(block.get("iata")) or "",
        _iata(departure.get("iata")) or "",
        str(departure.get("scheduled") or ""),
    )


def choose_record(
    records: list[dict[str, Any]], code: str, day: date, from_airport: str | None
) -> dict[str, Any] | None:
    """The record for this flight on this local departure date (ADR 036, decision 4).

    Keep the records whose ``flight.iata`` is the code, or whose ``flight.codeshared.flight_iata``
    is (the leg may hold either the operating or the marketing number). Of those keep the ones
    whose ``flight_date`` is the leg's date and, when the leg has a From airport, whose departure
    airport is it. Of several, the one that is not itself a codeshare, then the first by
    ``flight.iata``: a deterministic rule. None left means the provider does not have the flight
    (yet)."""
    wanted_date = day.isoformat()
    kept: list[dict[str, Any]] = []
    for record in records:
        block = _flight_block(record)
        shared = block.get("codeshared")
        shared_iata = _iata(shared.get("flight_iata")) if isinstance(shared, dict) else None
        if code not in (_iata(block.get("iata")), shared_iata):
            continue
        if record.get("flight_date") != wanted_date:
            continue
        departure = record.get("departure")
        if from_airport is not None and (
            not isinstance(departure, dict) or _iata(departure.get("iata")) != from_airport
        ):
            continue
        kept.append(record)
    if not kept:
        return None
    kept.sort(key=_order)
    return kept[0]


def error_code(payload: Any) -> str | None:
    """The provider's error code from ``{"error": {"code": ...}}``, if it is a plain identifier.
    One of the documented error bodies carries a route in its code, so a code that is not a plain
    identifier is dropped (it is never logged or acted on)."""
    error = payload.get("error") if isinstance(payload, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) and _CODE_SHAPE.match(code) else None


def parse_flight_status(
    payload: Any,
    carrier: str,
    number: str,
    day: date,
    *,
    fetched_at: datetime,
    from_airport: str | None = None,
    departure_time: dtime | None = None,
    departure_tz: str | None = None,
) -> FlightStatus | None:
    """Read a ``/v1/flights`` answer for one flight. ``None`` means the answer has no such flight
    (an empty ``data``, or no record for that date and airport). A body that is not an answer, or
    a record the strict model refuses, raises ``ValueError``."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("not a flights answer")
    records = [r for r in payload["data"] if isinstance(r, dict)]
    record = choose_record(records, f"{carrier}{number}".upper(), day, from_airport)
    if record is None:
        return None
    return parse_record(
        record, fetched_at, day=day, departure_time=departure_time, departure_tz=departure_tz
    )


# -- the client ----------------------------------------------------------------------------------


def _retry_after(response: httpx.Response) -> float | None:
    try:
        seconds = float(response.headers.get("Retry-After", ""))
    except ValueError:
        return None
    return seconds if seconds > 0 else None


class AviationstackClient:
    def __init__(
        self,
        settings: Settings,
        engine: Engine | None,
        transport: httpx.BaseTransport | None = None,
        *,
        now: Callable[[], float] = time.monotonic,
        utcnow: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._settings = settings
        self._engine = engine
        self._transport = transport
        self._now = now
        self._utcnow = utcnow
        self._lock = threading.Lock()  # one call in flight
        self._breaker = CircuitBreaker(
            failure_pause=60.0, rate_limit_pause=RATE_LIMIT_PAUSE_SECONDS, now=now
        )
        self._last_call: float | None = None
        self._quota_until = 0.0
        self._stopped_by: str | None = None
        # Tests must never reach the network: only an injected transport enables the provider.
        self.enabled = (
            settings.aviationstack_enabled
            and settings.aviationstack_key is not None
            and engine is not None
            and (settings.environment != "test" or transport is not None)
        )

    def flight_status(
        self,
        carrier: str,
        number: str,
        day: date,
        *,
        from_airport: str | None = None,
        departure_time: dtime | None = None,
        departure_tz: str | None = None,
        refresh: bool = False,
    ) -> FlightStatus | None:
        """The provider's status of flight ``carrier`` + ``number`` that leaves on ``day`` (the
        leg's local departure date), or ``None`` if the provider does not have it (yet). A call
        that finds nothing still counts against the budget.

        ``from_airport`` narrows the match; ``departure_time`` and ``departure_tz`` (the leg's own)
        let the parser tell which clock the provider's times are on. ``refresh`` is "Refresh now":
        it may use the 5 calls the poller leaves (decision 8).

        Raises :class:`FlightBudgetExhausted` (nothing was called) or :class:`ProviderUnavailable`
        (``reason``: ``disabled``, ``busy``, ``paced``, ``paused``, ``quota``, ``stopped``,
        ``database``, ``rate_limited``, ``timeout``, ``network``, ``http_error``, ``bad_response``).
        """
        carrier, number = carrier.strip().upper(), number.strip().upper()
        if not CARRIER.fullmatch(carrier) or not FLIGHT_NUMBER.fullmatch(number):
            raise ValueError("not a flight code")
        if from_airport is not None:
            from_airport = from_airport.strip().upper()
            if not AIRPORT.fullmatch(from_airport):
                raise ValueError("not an airport code")
        if not self.enabled or self._engine is None or self._settings.aviationstack_key is None:
            raise ProviderUnavailable("disabled")
        if not self._lock.acquire(blocking=False):
            raise ProviderUnavailable("busy")
        try:
            payload, fetched_at = self._call(carrier + number, from_airport, refresh)
        finally:
            self._lock.release()
        try:
            return parse_flight_status(
                payload,
                carrier,
                number,
                day,
                fetched_at=fetched_at,
                from_airport=from_airport,
                departure_time=departure_time,
                departure_tz=departure_tz,
            )
        except ValueError:
            pass  # only the class is logged below: a validation message quotes the offending value
        log.warning("aviationstack_unreadable", error="ValueError")
        self._breaker.record_failure()
        raise ProviderUnavailable("bad_response")

    def problem(self) -> Literal["not_set_up", "stopped", "quota", "paused"] | None:
        """Why a call would not be made right now, from what this process already knows, or
        ``None`` if one could be tried. It makes no call and touches no counter, so a read of a
        trip can show "Flight status is not available right now" without waiting on the provider
        (ADR 036, decision 11). Like the state it reads, it is per process and a restart clears it:
        ``not_set_up`` (no key, or switched off), ``stopped`` (the provider refused the key or the
        account), ``quota`` (it said its limit is reached), ``paused`` (the circuit breaker is
        open after failures)."""
        if not self.enabled:
            return "not_set_up"
        if self._stopped_by is not None:
            return "stopped"
        if self._now() < self._quota_until:
            return "quota"
        if self._breaker.state == "open":
            return "paused"
        return None

    # -- one call --------------------------------------------------------------------------------

    def _call(
        self, code: str, from_airport: str | None, refresh: bool
    ) -> tuple[dict[str, Any], datetime]:
        assert self._engine is not None  # noqa: S101
        settings = self._settings
        assert settings.aviationstack_key is not None  # noqa: S101
        if self._stopped_by is not None:
            raise ProviderUnavailable("stopped", code=self._stopped_by)
        now = self._now()
        if now < self._quota_until:
            raise ProviderUnavailable("quota", retry_after=self._quota_until - now)
        if not self._breaker.allow():
            raise ProviderUnavailable("paused")
        if self._last_call is not None:
            wait = self._last_call + settings.aviationstack_min_interval_seconds - now
            if wait > 0:
                self._breaker.cancel_probe()
                raise ProviderUnavailable("paced", retry_after=wait)
        cap = settings.aviationstack_monthly_budget + (
            settings.aviationstack_refresh_reserve if refresh else 0
        )
        reserved = False
        unreadable = False
        try:
            reserved = reserve_call_window(
                self._engine,
                PROVIDER,
                window_cap=cap,
                daily_budget=settings.aviationstack_daily_budget,
            )
        except SQLAlchemyError:
            unreadable = True
        if unreadable:  # outside the ``except``: nothing of the database's message stays attached
            self._breaker.cancel_probe()
            log.warning("aviationstack_budget_unreadable")
            raise ProviderUnavailable("database")
        if not reserved:
            self._breaker.cancel_probe()
            log.warning("aviationstack_budget_exhausted", refresh=refresh)
            raise FlightBudgetExhausted
        self._last_call = now
        params = {"access_key": settings.aviationstack_key.get_secret_value(), "flight_iata": code}
        if from_airport is not None:
            params["dep_iata"] = from_airport
        failure: str | None = None
        try:
            with httpx.Client(
                base_url=settings.aviationstack_base_url,
                headers={"User-Agent": settings.aviationstack_user_agent},
                timeout=settings.aviationstack_timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.get("/flights", params=params)
        except httpx.TimeoutException:
            failure = "timeout"
        except httpx.HTTPError:
            failure = "network"
        # Raised outside the ``except`` blocks: inside them the transport error would stay attached
        # as ``__context__``, and its text can carry the request URL, key included.
        if failure is not None:
            self._fail(failure)
        fetched_at = self._utcnow()
        try:
            body: Any = response.json()
        except ValueError:
            body = None
        code_ = error_code(body)
        if (isinstance(body, dict) and "error" in body) or response.status_code >= 400:
            self._refuse(response, code_)
        if not isinstance(body, dict):
            self._fail("bad_response")
        self._breaker.record_success()
        return body, fetched_at

    def _fail(self, reason: str, *, status: int | None = None, code: str | None = None) -> NoReturn:
        """Record a failure on the breaker and raise. Only the class of failure, the HTTP status
        and a well-formed error code are logged: never a URL, a message or exception text."""
        self._breaker.record_failure()
        log.warning("aviationstack_unavailable", reason=reason, status=status, code=code)
        raise ProviderUnavailable(reason, code=code)

    def _refuse(self, response: httpx.Response, code: str | None) -> NoReturn:
        """The provider answered with an error: act on its code, as decision 10 lists."""
        status = response.status_code
        if code in QUOTA_CODES or code in CREDENTIAL_CODES:
            self._breaker.record_success()  # the provider answered: it is up, just not for us
        if code in QUOTA_CODES:
            self._quota_until = self._now() + QUOTA_PAUSE_SECONDS
            log.error("aviationstack_quota", status=status, code=code)
            raise ProviderUnavailable("quota", code=code, retry_after=QUOTA_PAUSE_SECONDS)
        if code in CREDENTIAL_CODES:
            # Retrying cannot help: stop until the API restarts or its settings change.
            self._stopped_by = code
            log.error("aviationstack_stopped", status=status, code=code)
            raise ProviderUnavailable("stopped", code=code)
        if code in RATE_LIMIT_CODES or status == 429:
            retry_after = _retry_after(response)
            self._breaker.record_failure(rate_limited=True, retry_after=retry_after)
            log.warning("aviationstack_rate_limited", status=status, code=code)
            raise ProviderUnavailable(
                "rate_limited", code=code, retry_after=retry_after or RATE_LIMIT_PAUSE_SECONDS
            )
        self._fail("http_error", status=status, code=code)
