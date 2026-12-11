"""Firebase Cloud Messaging adapter: sends a flight alert to one phone (ADR 037, decisions 8 to 11).

Only the backend calls it, only to tell a person about a flight they are on, and never from a test,
CI or the app: tests inject a fake :class:`PushSender`, or an ``httpx.MockTransport`` for this
client's own HTTP behaviour. It provides what architecture section 6 requires of every provider:

* an identifying User-Agent (configuration) and a timeout (8 s),
* a daily budget reserved *before* the call in ``app.provider_usage`` (``fcm``, 200 a day),
* the circuit breaker of ``adapters/ratelimit.py`` after a failure of the service (not after the
  answer "this token is gone", which is about one phone),
* a fallback: a failure is an outcome the caller records (``transient``), never an exception that
  stops the poller.

**Authorisation.** FCM HTTP v1 wants a short-lived OAuth 2.0 access token for the scope
``https://www.googleapis.com/auth/firebase.messaging``. It is made from the service-account key
the way Google documents for service accounts: a JWT signed with the key (RS256, the one thing the
pinned ``cryptography`` package is used for) is exchanged at the token URL. The token is cached
until five minutes before it ends. No Google client library is used.

**Secrets.** The key (``DETOUR_FCM_SERVICE_ACCOUNT_JSON``, Render only), the access token and the
phones' registration tokens are never logged: nothing here logs a URL, a body, a message from Google
or an exception's text, only the class of failure, the HTTP status and Google's own well-formed
error code. ``logging.py`` redacts these values in free text as well.

**What leaves the server** is the notification (title, body from the fixed templates of
``flights/alerts.py``: the flight number, the leg's *To* name, the gate or the delay and, for a
delay, the *From* name), the data the tap needs (trip id, day, the leg's id, the template's code)
and the phone's token. Nothing else (``docs/privacy.md``).
"""

import base64
import json
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx
import structlog
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from detour_api.adapters.budget import reserve_call
from detour_api.adapters.ratelimit import CircuitBreaker
from detour_api.settings import Settings

log = structlog.get_logger("detour.fcm")

PROVIDER = "fcm"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
# The Android channel of the alerts; the app creates it when the switch is turned on.
CHANNEL_ID = "flight-alerts"
# A token is used until this long before it ends.
TOKEN_MARGIN_SECONDS = 300
TOKEN_LIFETIME_SECONDS = 3600
# FCM accepts a time-to-live of 0 to 28 days (read 2026-12-09); an alert is far shorter.
MAX_TTL_SECONDS = 2_419_200
RATE_LIMIT_PAUSE_SECONDS = 300.0

# What a send came to.
#   sent          FCM accepted the message
#   unregistered  FCM answered UNREGISTERED (404): the token is gone, delete it
#   invalid       FCM answered INVALID_ARGUMENT (400) for our fixed, valid message: delete the token
#   transient     a failure of the service, the network or our credentials: try again later
#   refused       no call was made (not set up, breaker open, budget spent): nothing was spent
PushOutcome = Literal["sent", "unregistered", "invalid", "transient", "refused"]

_ERROR_CODE = re.compile(r"[A-Z][A-Z_]{2,60}")


@dataclass(frozen=True)
class PushMessage:
    """One alert for one phone. ``data`` values are strings (FCM's rule)."""

    title: str
    body: str
    data: Mapping[str, str] = field(default_factory=dict)
    ttl_seconds: int = 3600
    channel_id: str = CHANNEL_ID


class PushSender(Protocol):
    """What the alert delivery needs from a push service; the real one is :class:`FcmClient`."""

    @property
    def enabled(self) -> bool: ...

    def problem(self) -> str | None:
        """Why a send would not be made right now, without making a call; ``None`` if one could be."""
        ...

    def send(self, token: str, message: PushMessage) -> PushOutcome: ...


@dataclass(frozen=True)
class ServiceAccount:
    client_email: str
    private_key: rsa.RSAPrivateKey
    project_id: str | None


def load_service_account(raw: str) -> ServiceAccount:
    """Read the key file's JSON. Raises ``ValueError`` (no detail: a message could quote the key)."""
    try:
        data = json.loads(raw)
        email = data["client_email"]
        pem = data["private_key"]
        project = data.get("project_id")
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("unreadable service account") from None
    if not isinstance(email, str) or not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("unreadable service account")
    return ServiceAccount(email, key, project if isinstance(project, str) else None)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def signed_assertion(account: ServiceAccount, audience: str, *, issued_at: int) -> str:
    """The JWT Google's token endpoint exchanges for an access token (RS256)."""
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = _b64(
        json.dumps(
            {
                "iss": account.client_email,
                "scope": SCOPE,
                "aud": audience,
                "iat": issued_at,
                "exp": issued_at + TOKEN_LIFETIME_SECONDS,
            },
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{claims}".encode()
    signature = account.private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{claims}.{_b64(signature)}"


def message_body(token: str, message: PushMessage) -> dict[str, Any]:
    """The HTTP v1 request body: a notification, the tap's data, high priority and a lifetime."""
    ttl = max(0, min(MAX_TTL_SECONDS, int(message.ttl_seconds)))
    return {
        "message": {
            "token": token,
            "notification": {"title": message.title, "body": message.body},
            "data": dict(message.data),
            "android": {
                "priority": "HIGH",
                "ttl": f"{ttl}s",
                "notification": {"channel_id": message.channel_id},
            },
        }
    }


def error_code(payload: Any) -> str | None:
    """Google's own code from an error body: the FCM ``errorCode`` detail, else the ``status``.
    Only a well-formed upper-case code is returned, so nothing free-form can reach a log."""
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    for detail in error.get("details") or []:
        if isinstance(detail, dict):
            code = detail.get("errorCode")
            if isinstance(code, str) and _ERROR_CODE.fullmatch(code):
                return code
    status = error.get("status")
    return status if isinstance(status, str) and _ERROR_CODE.fullmatch(status) else None


class FcmClient:
    def __init__(
        self,
        settings: Settings,
        engine: Engine | None,
        transport: httpx.BaseTransport | None = None,
        *,
        now: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self._settings = settings
        self._engine = engine
        self._transport = transport
        self._now = now
        self._wall = wall
        self._lock = threading.Lock()  # one token request at a time
        self._breaker = CircuitBreaker(
            failure_pause=60.0, rate_limit_pause=RATE_LIMIT_PAUSE_SECONDS, now=now
        )
        self._access_token: str | None = None
        self._token_until = 0.0
        self._stopped = False
        self._account: ServiceAccount | None = None
        raw = settings.fcm_service_account_json
        if settings.fcm_enabled and raw is not None:
            try:
                self._account = load_service_account(raw.get_secret_value())
            except ValueError:
                log.error("fcm_key_unreadable")  # nothing of the key is logged
        self._project_id = settings.fcm_project_id or (
            self._account.project_id if self._account is not None else None
        )
        # Tests must never reach the network: only an injected transport enables the provider.
        self.enabled = (
            self._account is not None
            and self._project_id is not None
            and engine is not None
            and (settings.environment != "test" or transport is not None)
        )

    def problem(self) -> str | None:
        if not self.enabled:
            return "not_set_up"
        if self._stopped:
            return "stopped"
        if self._breaker.state == "open":
            return "paused"
        return None

    # -- one send --------------------------------------------------------------------------------

    def send(self, token: str, message: PushMessage) -> PushOutcome:
        if self.problem() is not None or self._engine is None or self._account is None:
            return "refused"
        if not self._breaker.allow():
            return "refused"
        reserved = False
        unreadable = False
        try:
            reserved = reserve_call(self._engine, PROVIDER, self._settings.fcm_daily_budget)
        except SQLAlchemyError:
            unreadable = True
        if unreadable:  # outside the ``except``: nothing of the database's message stays attached
            self._breaker.cancel_probe()
            log.warning("fcm_budget_unreadable")
            return "refused"
        if not reserved:
            self._breaker.cancel_probe()
            log.warning("fcm_budget_exhausted")
            return "refused"
        access = self._access()
        if access is None:
            return "transient"
        return self._post(token, message, access)

    def _access(self) -> str | None:
        """A valid access token, from the cache or from Google; ``None`` if it cannot be had."""
        with self._lock:
            if self._access_token is not None and self._now() < self._token_until:
                return self._access_token
            assert self._account is not None  # noqa: S101
            settings = self._settings
            assertion = signed_assertion(
                self._account, settings.fcm_token_url, issued_at=int(self._wall())
            )
            failure: str | None = None
            response: httpx.Response | None = None
            try:
                with httpx.Client(
                    headers={"User-Agent": settings.fcm_user_agent},
                    timeout=settings.fcm_timeout_seconds,
                    transport=self._transport,
                ) as client:
                    response = client.post(
                        settings.fcm_token_url,
                        data={
                            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                            "assertion": assertion,
                        },
                    )
            except httpx.TimeoutException:
                failure = "timeout"
            except httpx.HTTPError:
                failure = "network"
            # Handled outside the ``except`` blocks: inside them the transport error stays attached
            # as ``__context__``, and its text can carry the request.
            if failure is not None or response is None:
                self._fail(failure or "network")
                return None
            body: Any
            try:
                body = response.json()
            except ValueError:
                body = None
            token = body.get("access_token") if isinstance(body, dict) else None
            if response.status_code != 200 or not isinstance(token, str) or not token:
                if response.status_code in (400, 401):
                    # Google refused the key itself: retrying cannot help until it is replaced.
                    self._stopped = True
                    log.error("fcm_key_refused", status=response.status_code)
                    self._breaker.record_success()
                    return None
                self._fail("token_http_error", status=response.status_code)
                return None
            lifetime = body.get("expires_in") if isinstance(body, dict) else None
            seconds = lifetime if isinstance(lifetime, int | float) and lifetime > 0 else 0
            self._access_token = token
            self._token_until = self._now() + max(0.0, float(seconds) - TOKEN_MARGIN_SECONDS)
            return token

    def _post(self, token: str, message: PushMessage, access: str) -> PushOutcome:
        settings = self._settings
        url = f"{settings.fcm_base_url}/v1/projects/{self._project_id}/messages:send"
        failure: str | None = None
        response: httpx.Response | None = None
        try:
            with httpx.Client(
                headers={
                    "User-Agent": settings.fcm_user_agent,
                    "Authorization": f"Bearer {access}",
                },
                timeout=settings.fcm_timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.post(url, json=message_body(token, message))
        except httpx.TimeoutException:
            failure = "timeout"
        except httpx.HTTPError:
            failure = "network"
        if failure is not None or response is None:
            self._fail(failure or "network")
            return "transient"
        status = response.status_code
        if status == 200:
            self._breaker.record_success()
            return "sent"
        try:
            code = error_code(response.json())
        except ValueError:
            code = None
        # Answers about this one phone: the service itself is up.
        if status == 404 and code == "UNREGISTERED":
            self._breaker.record_success()
            return "unregistered"
        if status == 400 and code == "INVALID_ARGUMENT":
            self._breaker.record_success()
            return "invalid"
        if status == 403 and code == "SENDER_ID_MISMATCH":
            # The token was made for another Firebase project (an APK built with another file): it
            # can never receive our messages, and says nothing about our own key.
            self._breaker.record_success()
            return "invalid"
        if status == 401:
            self._access_token = None  # the cached token was refused: make a new one next time
            self._fail("unauthenticated", status=status, code=code)
        elif status == 403:
            # The key lacks the right to send (the API is off or the role is missing).
            self._stopped = True
            self._breaker.record_success()
            log.error("fcm_forbidden", status=status, code=code)
        elif status == 429:
            self._breaker.record_failure(rate_limited=True, retry_after=_retry_after(response))
            log.warning("fcm_rate_limited", status=status, code=code)
        else:
            self._fail("http_error", status=status, code=code)
        return "transient"

    def _fail(self, reason: str, *, status: int | None = None, code: str | None = None) -> None:
        """Record a failure on the breaker. Only the class of failure, the HTTP status and a
        well-formed error code are logged: never a URL, a message or exception text."""
        self._breaker.record_failure()
        log.warning("fcm_unavailable", reason=reason, status=status, code=code)


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after")
    try:
        return float(raw) if raw is not None else None
    except ValueError:
        return None
