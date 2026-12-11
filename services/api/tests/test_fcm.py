"""The FCM adapter and the alert texts (ADR 037, step 6 of the flight plan).

No call reaches Google: the network is an ``httpx.MockTransport``, the service-account key is made
here (a throw-away RSA key: nothing in this file is a real credential), and the clocks are moved by
hand. The database's budget counter is replaced by a stub; the real counter is tested in
``test_flight_alerts.py``.
"""

import base64
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

from detour_api.adapters import fcm
from detour_api.adapters.fcm import FcmClient, PushMessage
from detour_api.flights.alerts import alert_text, flight_label
from detour_api.logging import REDACTED, configure_logging, redact, scrub_text
from detour_api.settings import Settings

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
ACCOUNT = json.dumps(
    {
        "type": "service_account",
        "project_id": "detour-test",
        "client_email": "alerts@detour-test.iam.gserviceaccount.com",
        "private_key": PEM,
        "token_uri": "https://oauth2.googleapis.com/token",
    }
)
# What a phone's token looks like: a long URL-safe string around a colon.
PHONE = "fAbC123xyz_-9:APA91b" + "Qz0_-" * 24
ACCESS = "ya29.a0AfH6SMB-test-access-token-0123456789"
MESSAGE = PushMessage(
    title="Flight update",
    body="TP 1234 to Rome: gate D11 · aviationstack",
    data={"kind": "flight_alert", "trip_id": "t1", "day": "1", "item_id": "i1"},
    ttl_seconds=5400,
)


def b64decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


# -- the words -----------------------------------------------------------------------------------

WORDS: list[tuple[str, dict[str, Any], str, str]] = [
    (
        "gate_assigned",
        {"value": "B12", "terminal": None},
        "FLIGHT_GATE_ASSIGNED",
        "TP 1234 to Rome: gate B12 · aviationstack",
    ),
    (
        "gate_assigned",
        {"value": "B12", "terminal": "1"},
        "FLIGHT_GATE_ASSIGNED",
        "TP 1234 to Rome: terminal 1, gate B12 · aviationstack",
    ),
    (
        "gate_changed",
        {"value": "B12", "previous": "D11"},
        "FLIGHT_GATE_CHANGED",
        "TP 1234 to Rome: gate changed to B12 (was D11) · aviationstack",
    ),
    (
        "delay_changed",
        {"value": "35", "previous": "0"},
        "FLIGHT_DELAYED",
        "TP 1234 to Rome is delayed by 35 min · aviationstack",
    ),
    (
        "delay_changed",
        {"value": "35", "previous": "0", "new_departure": "10:40"},
        "FLIGHT_DELAYED",
        "TP 1234 to Rome is delayed by 35 min, new departure 10:40 Lisbon time · aviationstack",
    ),
    (
        "delay_changed",
        {"value": "20", "previous": "45"},
        "FLIGHT_DELAY_REDUCED",
        "TP 1234 to Rome: delay now 20 min · aviationstack",
    ),
    (
        "delay_changed",
        {"value": "0", "previous": "30"},
        "FLIGHT_ON_TIME",
        "TP 1234 to Rome is now expected on time · aviationstack",
    ),
    (
        "cancelled",
        {},
        "FLIGHT_CANCELLED",
        "TP 1234 to Rome is shown as cancelled. Check with your airline. · aviationstack",
    ),
    (
        "diverted",
        {},
        "FLIGHT_DIVERTED",
        "TP 1234 to Rome is shown as diverted. Check with your airline. · aviationstack",
    ),
]


@pytest.mark.parametrize(("kind", "given", "code", "body"), WORDS)
def test_every_alert_has_one_fixed_text(
    kind: str, given: dict[str, Any], code: str, body: str
) -> None:
    arguments: dict[str, Any] = {
        "flight": flight_label("TP", "1234"),
        "city": "Rome",
        "value": None,
        "previous": None,
        "terminal": None,
        "new_departure": None,
        "departure_city": "Lisbon",
        **given,
    }
    words = alert_text(kind, **arguments)
    assert words is not None
    assert (words.code, words.title, words.body) == (code, "Flight update", body)


def test_departed_and_landed_have_no_text_and_a_flight_without_a_number_is_your_flight() -> None:
    plain: dict[str, Any] = {
        "flight": "x",
        "city": "Rome",
        "value": None,
        "previous": None,
        "terminal": None,
        "new_departure": None,
        "departure_city": None,
    }
    assert alert_text("departed", **plain) is None
    assert alert_text("landed", **plain) is None
    assert alert_text("gate_assigned", **plain) is None  # no gate to name
    assert flight_label(None, None) == "your flight"
    assert flight_label("TP", None) == "your flight"
    words = alert_text("cancelled", **{**plain, "flight": flight_label(None, None)})
    assert words is not None and words.body.startswith("your flight to Rome is shown as cancelled")


# -- the key and the signed request --------------------------------------------------------------


def test_the_assertion_is_a_jwt_signed_with_the_key_for_the_fcm_scope() -> None:
    account = fcm.load_service_account(ACCOUNT)
    assert account.project_id == "detour-test"
    jwt = fcm.signed_assertion(account, "https://oauth2.googleapis.com/token", issued_at=1_000_000)
    header, claims, signature = jwt.split(".")
    assert json.loads(b64decode(header)) == {"alg": "RS256", "typ": "JWT"}
    assert json.loads(b64decode(claims)) == {
        "iss": "alerts@detour-test.iam.gserviceaccount.com",
        "scope": "https://www.googleapis.com/auth/firebase.messaging",
        "aud": "https://oauth2.googleapis.com/token",
        "iat": 1_000_000,
        "exp": 1_003_600,
    }
    # The public half of the key verifies it (raises if not).
    KEY.public_key().verify(
        b64decode(signature), f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256()
    )


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "{}",
        json.dumps({"client_email": "a@b", "private_key": "not a key"}),
        json.dumps({"client_email": "a@b"}),
        json.dumps([1, 2]),
    ],
)
def test_an_unreadable_key_file_is_refused_without_quoting_it(raw: str) -> None:
    with pytest.raises(ValueError, match="unreadable service account") as caught:
        fcm.load_service_account(raw)
    assert "not a key" not in str(caught.value) and caught.value.__cause__ is None


def test_the_request_is_a_high_priority_notification_with_its_data_and_lifetime() -> None:
    body = fcm.message_body(PHONE, MESSAGE)["message"]
    assert body["token"] == PHONE
    assert body["notification"] == {"title": MESSAGE.title, "body": MESSAGE.body}
    assert body["data"] == dict(MESSAGE.data)
    assert body["android"] == {
        "priority": "HIGH",
        "ttl": "5400s",
        "notification": {"channel_id": "flight-alerts"},
    }
    # FCM's lifetime runs from 0 to 28 days.
    too_long = PushMessage("t", "b", ttl_seconds=10**9)
    assert fcm.message_body(PHONE, too_long)["message"]["android"]["ttl"] == "2419200s"
    assert fcm.message_body(PHONE, PushMessage("t", "b", ttl_seconds=-5))["message"]["android"][
        "ttl"
    ] == ("0s")


def test_error_codes_are_read_only_when_well_formed() -> None:
    fcm_error = {
        "error": {
            "code": 404,
            "status": "NOT_FOUND",
            "message": f"free text with {PHONE}",
            "details": [
                {
                    "@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
                    "errorCode": "UNREGISTERED",
                }
            ],
        }
    }
    assert fcm.error_code(fcm_error) == "UNREGISTERED"
    del fcm_error["error"]["details"]
    assert fcm.error_code(fcm_error) == "NOT_FOUND"
    assert fcm.error_code({"error": {"status": "not a code at all"}}) is None
    assert fcm.error_code({"error": {"details": [{"errorCode": PHONE}]}}) is None
    assert fcm.error_code("text") is None and fcm.error_code({"error": 5}) is None


# -- the client ----------------------------------------------------------------------------------


class Clock:
    """The monotonic and the wall clock of the client, moved by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Budget:
    def __init__(self) -> None:
        self.allow = True
        self.broken = False
        self.calls: list[tuple[str, int]] = []

    def __call__(self, engine: Any, provider: str, daily_budget: int) -> bool:
        if self.broken:
            raise OperationalError("SELECT", {}, Exception("secret detail"))
        self.calls.append((provider, daily_budget))
        return self.allow


class Rig:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, **settings: Any) -> None:
        self.requests: list[httpx.Request] = []
        self.clock = Clock()
        self.budget = Budget()
        self.token_lifetime = 3600
        self.token_answer: Callable[[httpx.Request], httpx.Response] = self._token
        self.send_answer: Callable[[httpx.Request], httpx.Response] = lambda r: httpx.Response(
            200, json={"name": "projects/detour-test/messages/0:1"}
        )
        monkeypatch.setattr(fcm, "reserve_call", self.budget)
        given: dict[str, Any] = {
            "fcm_service_account_json": SecretStr(ACCOUNT),
            "fcm_project_id": "detour-test",
            **settings,
        }
        self.settings = Settings(environment="test", **given)
        self.client = FcmClient(
            self.settings,
            create_engine("postgresql+psycopg://x@localhost/none"),
            httpx.MockTransport(self._handle),
            now=self.clock,
            wall=lambda: 1_700_000_000.0 + self.clock.now,
        )

    def _token(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "access_token": ACCESS,
                "expires_in": self.token_lifetime,
                "token_type": "Bearer",
            },
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "oauth2.googleapis.com":
            return self.token_answer(request)
        return self.send_answer(request)

    def sends(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == "fcm.googleapis.com"]

    def tokens(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == "oauth2.googleapis.com"]

    def reply(self, status: int, body: Any = None, **headers: str) -> None:
        self.send_answer = lambda r: httpx.Response(status, json=body, headers=headers)

    def later(self, seconds: float) -> None:
        self.clock.now += seconds

    def send(self) -> fcm.PushOutcome:
        return self.client.send(PHONE, MESSAGE)


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(monkeypatch)


def fcm_error(status: int, name: str, code: str) -> dict[str, Any]:
    return {
        "error": {
            "code": status,
            "status": name,
            "message": f"a message that could quote {PHONE}",
            "details": [
                {"@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError", "errorCode": code}
            ],
        }
    }


def test_a_send_posts_the_message_to_the_project_with_a_bearer_token(rig: Rig) -> None:
    assert rig.send() == "sent"
    (token_request,) = rig.tokens()
    form = dict(httpx.QueryParams(token_request.content.decode()))
    assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
    claims = json.loads(b64decode(form["assertion"].split(".")[1]))
    assert claims["scope"] == fcm.SCOPE and claims["iat"] == 1_700_001_000
    (request,) = rig.sends()
    assert str(request.url) == "https://fcm.googleapis.com/v1/projects/detour-test/messages:send"
    assert request.headers["authorization"] == f"Bearer {ACCESS}"
    assert request.headers["user-agent"].startswith("Detour-backend/")
    assert json.loads(request.content) == fcm.message_body(PHONE, MESSAGE)
    assert rig.budget.calls == [("fcm", 200)]  # reserved before the call, a ceiling of 200 a day


def test_the_access_token_is_cached_until_five_minutes_before_it_ends(rig: Rig) -> None:
    assert rig.send() == "sent" and rig.send() == "sent"
    assert len(rig.tokens()) == 1 and len(rig.sends()) == 2
    rig.later(3600 - 301)  # still a valid token, 301 s from its end
    assert rig.send() == "sent" and len(rig.tokens()) == 1
    rig.later(2)  # inside the last five minutes: a new one
    assert rig.send() == "sent" and len(rig.tokens()) == 2


def test_an_unregistered_or_invalid_token_is_an_answer_about_the_phone_not_a_failure(
    rig: Rig,
) -> None:
    rig.reply(404, fcm_error(404, "NOT_FOUND", "UNREGISTERED"))
    assert rig.send() == "unregistered"
    rig.reply(400, fcm_error(400, "INVALID_ARGUMENT", "INVALID_ARGUMENT"))
    assert rig.send() == "invalid"
    # A token made for another Firebase project can never receive ours.
    rig.reply(403, fcm_error(403, "PERMISSION_DENIED", "SENDER_ID_MISMATCH"))
    assert rig.send() == "invalid"
    assert rig.client.problem() is None  # the service is up, and the key is fine
    rig.reply(200, {})
    assert rig.send() == "sent"


@pytest.mark.parametrize("status", [500, 503])
def test_a_server_error_is_transient_and_pauses_sending_with_one_probe_after(
    rig: Rig, status: int
) -> None:
    rig.reply(status, fcm_error(status, "UNAVAILABLE", "UNAVAILABLE"))
    assert rig.send() == "transient"
    assert rig.client.problem() == "paused"
    before = len(rig.requests)
    assert rig.send() == "refused" and len(rig.requests) == before  # no call while paused
    rig.later(61)
    rig.reply(200, {})
    assert rig.send() == "sent" and rig.client.problem() is None  # the probe closed it


def test_a_429_waits_for_retry_after_or_five_minutes(rig: Rig) -> None:
    rig.reply(429, fcm_error(429, "RESOURCE_EXHAUSTED", "QUOTA_EXCEEDED"), **{"Retry-After": "600"})
    assert rig.send() == "transient"
    rig.later(299)
    assert rig.client.problem() == "paused"
    rig.later(400)  # 699 s: past Retry-After
    assert rig.client.problem() is None


def test_a_refused_access_token_is_dropped_and_made_again(rig: Rig) -> None:
    assert rig.send() == "sent"
    rig.reply(401, fcm_error(401, "UNAUTHENTICATED", "UNAUTHENTICATED"))
    assert rig.send() == "transient"
    rig.later(61)
    rig.reply(200, {})
    assert rig.send() == "sent"
    assert len(rig.tokens()) == 2


def test_a_key_without_the_right_to_send_stops_sending_until_restart(rig: Rig) -> None:
    rig.reply(403, fcm_error(403, "PERMISSION_DENIED", "PERMISSION_DENIED"))
    assert rig.send() == "transient"
    assert rig.client.problem() == "stopped"
    rig.later(10_000)
    assert rig.send() == "refused"


@pytest.mark.parametrize("status", [400, 401])
def test_google_refusing_the_key_stops_sending_until_restart(rig: Rig, status: int) -> None:
    rig.token_answer = lambda r: httpx.Response(status, json={"error": "invalid_grant"})
    assert rig.send() == "transient"
    assert rig.client.problem() == "stopped" and not rig.sends()


def test_a_token_endpoint_failure_is_transient_and_pauses(rig: Rig) -> None:
    rig.token_answer = lambda r: httpx.Response(503, json={})
    assert rig.send() == "transient" and rig.client.problem() == "paused" and not rig.sends()
    rig.token_answer = lambda r: httpx.Response(200, json={"access_token": 5})
    rig.later(61)
    assert rig.send() == "transient"  # an answer without a token is not one


@pytest.mark.parametrize(
    "fail", [httpx.ConnectTimeout("t"), httpx.ConnectError("cannot reach host")]
)
def test_a_timeout_or_a_dead_network_is_transient(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, fail: Exception
) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise fail

    rig.send_answer = boom
    assert rig.send() == "transient" and rig.client.problem() == "paused"


def test_a_spent_or_unreadable_budget_makes_no_call(rig: Rig) -> None:
    rig.budget.allow = False
    assert rig.send() == "refused" and not rig.requests
    rig.budget.allow, rig.budget.broken = True, True
    assert rig.send() == "refused" and not rig.requests
    rig.budget.broken = False
    assert rig.send() == "sent"


def test_the_feature_is_off_without_a_key_a_project_or_in_tests_without_a_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine("postgresql+psycopg://x@localhost/none")
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={}))
    on = Settings(environment="test", fcm_service_account_json=SecretStr(ACCOUNT))
    assert FcmClient(on, engine, transport).enabled
    # The project id may come from the key file; the setting overrides it.
    assert FcmClient(on, engine, transport)._project_id == "detour-test"
    named = Settings(
        environment="test",
        fcm_service_account_json=SecretStr(ACCOUNT),
        fcm_project_id="other",
    )
    assert FcmClient(named, engine, transport)._project_id == "other"
    assert not FcmClient(on, engine).enabled  # tests never reach the network
    assert not FcmClient(on, None, transport).enabled  # no database: no budget
    assert not FcmClient(Settings(environment="test"), engine, transport).enabled  # no key
    assert not FcmClient(
        Settings(
            environment="test",
            fcm_service_account_json=SecretStr(ACCOUNT),
            fcm_enabled=False,
        ),
        engine,
        transport,
    ).enabled
    broken = Settings(environment="test", fcm_service_account_json=SecretStr("{nope"))
    assert not FcmClient(broken, engine, transport).enabled
    no_project = json.dumps({**json.loads(ACCOUNT), "project_id": None})
    odd = Settings(environment="test", fcm_service_account_json=SecretStr(no_project))
    assert not FcmClient(odd, engine, transport).enabled
    refused = FcmClient(Settings(environment="test"), engine, transport)
    assert refused.problem() == "not_set_up" and refused.send(PHONE, MESSAGE) == "refused"


def test_settings_defaults_follow_the_adr_and_the_key_is_a_secret() -> None:
    s = Settings(environment="test", fcm_service_account_json=SecretStr(ACCOUNT))
    assert (s.fcm_daily_budget, s.fcm_timeout_seconds) == (200, 8.0)
    assert s.fcm_base_url == "https://fcm.googleapis.com"
    assert PEM not in repr(s) and "private_key" not in repr(s) and "BEGIN" not in str(s)
    with pytest.raises(ValueError, match="https"):
        Settings(environment="test", fcm_base_url="http://fcm.googleapis.com")
    with pytest.raises(ValueError, match="https"):
        Settings(environment="test", fcm_token_url="http://oauth2.googleapis.com/token")


# -- nothing secret reaches a log ----------------------------------------------------------------


def test_no_token_and_no_key_appears_in_a_log_line_or_an_exception(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("DEBUG")
    seen: list[str] = []
    attempts: list[Callable[[Rig], None]] = [
        lambda r: r.reply(500, fcm_error(500, "INTERNAL", "INTERNAL")),
        lambda r: r.reply(401, fcm_error(401, "UNAUTHENTICATED", "UNAUTHENTICATED")),
        lambda r: r.reply(403, fcm_error(403, "PERMISSION_DENIED", "PERMISSION_DENIED")),
        lambda r: r.reply(429, fcm_error(429, "RESOURCE_EXHAUSTED", "QUOTA_EXCEEDED")),
        lambda r: r.reply(404, fcm_error(404, "NOT_FOUND", "UNREGISTERED")),
        lambda r: setattr(r, "token_answer", lambda q: httpx.Response(400, json={"error": PEM})),
        lambda r: setattr(r.budget, "allow", False),
    ]
    for prepare in attempts:
        rig = Rig(monkeypatch)
        prepare(rig)
        seen.append(repr(rig.send()))

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url} with {ACCESS} and {PHONE}")

    rig = Rig(monkeypatch)
    rig.send_answer = refused
    seen.append(repr(rig.send()))
    # An unreadable key file is logged as that and nothing more.
    Rig(
        monkeypatch,
        fcm_service_account_json=SecretStr(ACCOUNT.replace(PEM[:60].replace("\n", "\\n"), "x")),
    )
    out = capsys.readouterr().out
    assert out and "fcm" in out  # the failures were logged...
    secrets = (PHONE, ACCESS, PEM.strip().splitlines()[1], "BEGIN PRIVATE KEY", ACCOUNT[:40])
    for secret in secrets:  # ...without a token or a key
        assert secret not in out and secret not in " ".join(seen)


def test_the_log_redacts_phone_tokens_access_tokens_jwts_and_keys() -> None:
    account = fcm.load_service_account(ACCOUNT)
    jwt = fcm.signed_assertion(account, "https://oauth2.googleapis.com/token", issued_at=1)
    text = (
        f"send to {PHONE} failed; Bearer {ACCESS}; assertion={jwt}; "
        f"key {ACCOUNT}; again ya29.zzzzzzzzzzzzzzzzzzzz"
    )
    scrubbed = scrub_text(text)
    for secret in (PHONE, ACCESS, jwt, PEM.splitlines()[1], "ya29.zzz", "BEGIN PRIVATE KEY"):
        assert secret not in scrubbed
    assert scrubbed.count(REDACTED) >= 4
    # Ordinary text is left alone: times, ids and the like are not tokens.
    plain = "TP 1234 at 10:05:00 for 123e4567-e89b-12d3-a456-426614174000:abc"
    assert scrub_text(plain) == plain
    # Values under sensitive keys never get as far as the text.
    cleaned = redact(
        {"push_token": PHONE, "fcm_service_account_json": ACCOUNT, "private_key": PEM, "n": 1}
    )
    assert cleaned == {
        "push_token": REDACTED,
        "fcm_service_account_json": REDACTED,
        "private_key": REDACTED,
        "n": 1,
    }
