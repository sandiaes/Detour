"""Structured JSON logging with redaction.

Rules:
* Values under sensitive keys (token, secret, password, authorization, cookie, api key, database
  url) are replaced before anything is written.
* Bearer tokens, ``user:password@`` parts of URLs and ``access_key=`` query values (aviationstack,
  ADR 036), FCM registration tokens, Google OAuth tokens, signed JWTs and PEM private keys (ADR 037)
  are scrubbed from free text as well, so a secret in an exception message does not reach the log.
* Request logs carry the method, the path (never the query string), the status and the duration.
  Headers and bodies are never logged.
"""

import logging
import re
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog

REDACTED = "[REDACTED]"

_SENSITIVE_KEY_PARTS = (
    "token",
    "secret",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
    "api-key",
    "access_key",
    "database_url",
    "credential",
    "private_key",
    "service_account",
)
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+")
_URL_CREDENTIALS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")
# aviationstack (ADR 036) takes its key in the query string: ``?access_key=<key>``. Any URL, log
# line or exception text that carries it loses the value, whether the parameter is plain or the
# name or the "=" is percent-encoded, and whatever ends the value (&, space, quote, end).
_ACCESS_KEY = re.compile(r"(?i)\b(access(?:_|%5f)key)(=|%3d)[^&\s\"'<>)\]]*")
_DT_TOKEN = re.compile(r"\bdt1\.[0-9a-f]{32}\.[A-Za-z0-9_-]{43}\b")
# Flight alerts through FCM (ADR 037): a phone's registration token ("<id>:APA91b...", long and made
# of URL-safe characters), Google's OAuth access token ("ya29."), the signed JWT sent to get it, and
# the service-account key's PEM block, whether its line breaks are real or the JSON "\n" escape.
_FCM_TOKEN = re.compile(r"\b[A-Za-z0-9_-]{11,}:[A-Za-z0-9_-]{40,}")
_OAUTH_TOKEN = re.compile(r"\bya29\.[A-Za-z0-9._~+/=-]{10,}")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.DOTALL
)


def _is_sensitive(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def scrub_text(text: str) -> str:
    text = _BEARER.sub(rf"\1 {REDACTED}", text)
    text = _URL_CREDENTIALS.sub(rf"\1{REDACTED}@", text)
    text = _ACCESS_KEY.sub(rf"\1\2{REDACTED}", text)
    text = _PRIVATE_KEY.sub(REDACTED, text)
    text = _JWT.sub(REDACTED, text)
    text = _OAUTH_TOKEN.sub(REDACTED, text)
    text = _FCM_TOKEN.sub(REDACTED, text)
    return _DT_TOKEN.sub(REDACTED, text)


def redact(value: Any, key: str | None = None) -> Any:
    """Return a copy of ``value`` with secrets removed."""
    if key is not None and _is_sensitive(key):
        return REDACTED
    if isinstance(value, Mapping):
        return {str(k): redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return scrub_text(value)
    return value


def redaction_processor(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    return {str(k): redact(v, str(k)) for k, v in event_dict.items()}


def configure_logging(level: str = "INFO") -> None:
    """Send structlog and the standard library (uvicorn, alembic, sqlalchemy) to JSON on stdout."""
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.format_exc_info,  # before redaction, so tracebacks are scrubbed
        redaction_processor,
    ]
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(sort_keys=True),
        ],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # HTTP client libraries log full URLs, query strings included, at INFO.
    # httpx2 and httpcore2 are what Starlette's TestClient prefers when installed (they are not
    # a dependency of this project, but a machine may have them); silence them as well.
    for name in ("httpx", "httpcore", "httpx2", "httpcore2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        named = logging.getLogger(name)
        named.handlers = []
        named.propagate = True


def get_logger(name: str = "detour") -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger
