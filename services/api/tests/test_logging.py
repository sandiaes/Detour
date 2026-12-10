import json

import pytest
from fastapi.testclient import TestClient

from detour_api.logging import REDACTED, configure_logging, get_logger, redact, scrub_text
from detour_api.main import create_app
from detour_api.settings import Settings


def test_sensitive_keys_are_redacted_at_any_depth() -> None:
    cleaned = redact(
        {
            "event": "x",
            "Authorization": "Bearer abc",
            "nested": {"password": "p", "token_secret": "s", "ok": 1},
            "list": [{"api_key": "k"}],
            "database_url": "postgresql://u:p@h/db",
            "installation_id": "keep-me",
        }
    )
    assert cleaned["Authorization"] == REDACTED
    assert cleaned["nested"] == {"password": REDACTED, "token_secret": REDACTED, "ok": 1}
    assert cleaned["list"] == [{"api_key": REDACTED}]
    assert cleaned["database_url"] == REDACTED
    assert cleaned["installation_id"] == "keep-me"


def test_secrets_inside_text_are_scrubbed() -> None:
    assert "abc.def" not in scrub_text("header was Bearer abc.def and more")
    assert "hunter2" not in scrub_text(
        "could not connect to postgresql://user:hunter2@db.example.org/x"
    )
    token = "dt1." + "a" * 32 + "." + "B" * 43
    assert token not in scrub_text(f"token={token}")
    assert scrub_text("plain text stays") == "plain text stays"


def test_log_lines_are_json_and_redacted(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    get_logger("test").info(
        "connect", url="postgresql://u:secretpw@h/db", password="pw", note="fine"
    )
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["event"] == "connect"
    assert line["level"] == "info"
    assert line["note"] == "fine"
    assert line["password"] == REDACTED
    assert "secretpw" not in json.dumps(line)


def test_exception_text_is_scrubbed(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    try:
        raise RuntimeError("failed for postgresql://user:topsecret@host/db")
    except RuntimeError:
        get_logger("test").exception("boom")
    assert "topsecret" not in capsys.readouterr().out


def test_request_logs_carry_no_token_or_query_string(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    with TestClient(create_app(settings)) as client:
        token = client.post("/v1/installations").json()["token"]
        client.get(
            "/v1/installations/me?secret=hunter2", headers={"Authorization": f"Bearer {token}"}
        )
    out = capsys.readouterr().out
    assert token not in out
    assert "hunter2" not in out
    requests = [json.loads(x) for x in out.splitlines() if '"event": "request"' in x]
    assert [(r["method"], r["path"], r["status"]) for r in requests] == [
        ("POST", "/v1/installations", 201),
        ("GET", "/v1/installations/me", 200),
    ]
    assert all(r["request_id"] and r["duration_ms"] >= 0 for r in requests)


# -- aviationstack's key travels in the query string (ADR 036, decision 14) -----------------------

KEY = "k3y-SECRET-0123456789abcdef"


@pytest.mark.parametrize(
    "text",
    [
        f"GET https://api.aviationstack.com/v1/flights?access_key={KEY}&flight_iata=TP1234",
        f"GET https://api.aviationstack.com/v1/flights?flight_iata=TP1234&access_key={KEY}",
        f"url='https://api.aviationstack.com/v1/flights?access_key={KEY}'",
        f'"https://x/v1/flights?access_key={KEY}"',
        f"(https://x/v1/flights?access_key={KEY})",
        f"ACCESS_KEY={KEY}",
        f"access%5Fkey%3D{KEY}&x=1",
        f"Client error '401' for url 'https://x/v1/flights?access_key={KEY}&dep_iata=LIS'\nFor more",
    ],
)
def test_the_aviationstack_key_is_scrubbed_from_text(text: str) -> None:
    cleaned = scrub_text(text)
    assert KEY not in cleaned
    assert REDACTED in cleaned


def test_scrubbing_the_key_keeps_the_rest_of_the_url() -> None:
    cleaned = scrub_text(
        f"https://api.aviationstack.com/v1/flights?access_key={KEY}&flight_iata=TP1234"
    )
    assert (
        cleaned
        == f"https://api.aviationstack.com/v1/flights?access_key={REDACTED}&flight_iata=TP1234"
    )


def test_text_that_merely_mentions_access_keys_is_left_alone() -> None:
    assert scrub_text("the error code invalid_access_key was returned") == (
        "the error code invalid_access_key was returned"
    )
    assert scrub_text("an access key is needed") == "an access key is needed"


def test_a_value_under_an_access_key_field_is_redacted() -> None:
    cleaned = redact({"access_key": KEY, "params": {"access_key": KEY, "flight_iata": "TP1234"}})
    assert cleaned == {
        "access_key": REDACTED,
        "params": {"access_key": REDACTED, "flight_iata": "TP1234"},
    }


def test_the_key_in_a_log_line_or_an_exception_never_reaches_stdout(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    url = f"https://api.aviationstack.com/v1/flights?access_key={KEY}&flight_iata=TP1234"
    get_logger("test").info("call", url=url, note=f"fetching {url}")
    try:
        raise RuntimeError(f"Server error for url '{url}'")
    except RuntimeError:
        get_logger("test").exception("boom")
    out = capsys.readouterr().out
    assert KEY not in out
    assert "flight_iata=TP1234" in out


def test_the_http_client_loggers_stay_quiet_so_urls_are_not_logged_at_all(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import logging

    configure_logging("INFO")
    logging.getLogger("httpx").info(
        f'HTTP Request: GET https://x/v1/flights?access_key={KEY} "200 OK"'
    )
    assert KEY not in capsys.readouterr().out
