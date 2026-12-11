"""Flight alerts (ADR 037, step 6): the push token's life, who is told, and each alert sent once.

No call reaches Google: the push service is a fake that records what it was given and answers as
the test says, and the provider is the same mock as in ``test_flight_poller.py``. Everything else
(the database, the poller's run, the endpoints) is real.
"""

import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from detour_api.adapters.fcm import PushMessage, PushOutcome
from detour_api.flights import alerts, background
from detour_api.images.store import MemoryImageStore
from detour_api.logging import configure_logging
from detour_api.main import create_app
from detour_api.settings import Settings
from tests.conftest import TEST_SECRET, ApiEnv
from tests.test_api_flight_status import DEPARTURE as STATUS_DEPARTURE
from tests.test_api_flight_status import Clock as StatusClock
from tests.test_api_flight_status import Provider
from tests.test_api_trips import code, sql
from tests.test_flight_poller import (  # noqa: F401  (pe is a fixture)
    DEPARTURE,
    KEY,
    H,
    M,
    PollEnv,
    _flight,
    _other,
    pe,
)

pytestmark = pytest.mark.db

TOKEN_OWNER = "ownerAAAA1111:APA91b" + "Oo1_-" * 24
TOKEN_PARTNER = "partnerBBB2222:APA91b" + "Pp2_-" * 24
TOKEN_THIRD = "thirdCCCCC3333:APA91b" + "Tt3_-" * 24


class FakePush:
    """The push service, as far as the delivery goes: what was sent, and the answer to give."""

    enabled = True

    def __init__(self) -> None:
        self.sent: list[tuple[str, PushMessage]] = []
        self.answers: list[PushOutcome] = []
        self.refusing = False

    def problem(self) -> str | None:
        return "paused" if self.refusing else None

    def send(self, token: str, message: PushMessage) -> PushOutcome:
        if self.refusing:
            return "refused"
        outcome: PushOutcome = self.answers.pop(0) if self.answers else "sent"
        if outcome != "refused":
            self.sent.append((token, message))
        return outcome

    def bodies(self) -> list[str]:
        return [m.body for _, m in self.sent]

    def tokens(self) -> set[str]:
        return {t for t, _ in self.sent}


def _device(env: ApiEnv, headers: dict[str, str]) -> str:
    device: str = env.client.get("/v1/me", headers=headers).json()["device_id"]
    return device


def _put(env: ApiEnv, headers: dict[str, str], token: str, device: str | None = None) -> Any:
    return env.client.put(
        f"/v1/me/devices/{device or _device(env, headers)}/push-token",
        json={"token": token},
        headers=headers,
    )


def _tokens(env: ApiEnv) -> dict[str, str]:
    return {str(d): t for d, t in sql(env, "SELECT device_id, token FROM app.device_push_token")}


def _share(env: ApiEnv, trip: dict[str, Any], headers: dict[str, str]) -> str:
    person: str = env.client.get("/v1/me", headers=headers).json()["person_id"]
    sql(
        env,
        "INSERT INTO app.trip_member (trip_id, person_id, role, added_by) VALUES (%s, %s, 'editor', %s)",
        trip["id"],
        person,
        str(env.installation_id),
    )
    return person


# -- the push token's life ------------------------------------------------------------------------


def test_a_phone_saves_and_forgets_its_own_push_token(
    api_env: ApiEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("DEBUG")
    c, h = api_env.client, api_env.headers
    me = c.get("/v1/me", headers=h).json()
    assert me["devices"][0]["push_enabled"] is False
    saved = _put(api_env, h, TOKEN_OWNER)
    assert saved.status_code == 204 and saved.content == b""
    assert _tokens(api_env) == {str(api_env.installation_id): TOKEN_OWNER}
    me = c.get("/v1/me", headers=h).json()
    assert me["devices"][0]["push_enabled"] is True
    assert TOKEN_OWNER not in c.get("/v1/me", headers=h).text  # the token is never returned
    # A new token (Firebase rotated it) replaces the old one.
    assert _put(api_env, h, TOKEN_THIRD).status_code == 204
    assert list(_tokens(api_env).values()) == [TOKEN_THIRD]
    gone = c.delete(f"/v1/me/devices/{api_env.installation_id}/push-token", headers=h)
    assert gone.status_code == 204 and _tokens(api_env) == {}
    assert c.get("/v1/me", headers=h).json()["devices"][0]["push_enabled"] is False
    # Turning it off twice is not an error.
    again = c.delete(f"/v1/me/devices/{api_env.installation_id}/push-token", headers=h)
    assert again.status_code == 204
    out = capsys.readouterr().out
    assert "push_token_saved" in out and "push_token_deleted" in out
    assert TOKEN_OWNER not in out and TOKEN_THIRD not in out


def test_only_the_phone_itself_sets_its_push_token(api_env: ApiEnv) -> None:
    c, h = api_env.client, api_env.headers
    other = api_env.other_installation()
    other_id = _device(api_env, other)
    for device in (other_id, str(uuid.uuid4())):
        refused = c.put(
            f"/v1/me/devices/{device}/push-token", json={"token": TOKEN_OWNER}, headers=h
        )
        assert refused.status_code == 403 and code(refused) == "own_device_only"
        refused = c.delete(f"/v1/me/devices/{device}/push-token", headers=h)
        assert refused.status_code == 403 and code(refused) == "own_device_only"
    # Not even for another phone of the same person.
    assert (
        c.post(
            "/v1/installations/join", json={"code": _link(api_env, h)}, headers=other
        ).status_code
        == 200
    )
    mine = c.put(
        f"/v1/me/devices/{api_env.installation_id}/push-token",
        json={"token": TOKEN_OWNER},
        headers=other,
    )
    assert mine.status_code == 403
    assert _tokens(api_env) == {}
    unsigned = c.put(
        f"/v1/me/devices/{api_env.installation_id}/push-token", json={"token": TOKEN_OWNER}
    )
    assert unsigned.status_code == 401


def _link(env: ApiEnv, headers: dict[str, str]) -> str:
    code_: str = env.client.post("/v1/me/link-codes", headers=headers).json()["code"]
    return code_


@pytest.mark.parametrize(
    "body",
    [
        {"token": "short"},
        {"token": "x" * 4097},
        {"token": "has spaces in it and is long enough"},
        {"token": TOKEN_OWNER, "platform": "ios"},
        {"token": TOKEN_OWNER, "extra": 1},
        {},
    ],
)
def test_a_bad_token_is_refused_and_nothing_is_stored(
    api_env: ApiEnv, body: dict[str, Any]
) -> None:
    r = api_env.client.put(
        f"/v1/me/devices/{api_env.installation_id}/push-token", json=body, headers=api_env.headers
    )
    assert r.status_code == 422
    assert _tokens(api_env) == {}


def test_a_token_belongs_to_one_phone(api_env: ApiEnv) -> None:
    """The same token sent from another phone (an app restored on a new one) moves, so an alert
    never goes twice to the same Firebase installation."""
    first, second = api_env.headers, api_env.other_installation()
    assert _put(api_env, first, TOKEN_OWNER).status_code == 204
    assert _put(api_env, second, TOKEN_OWNER).status_code == 204
    assert _tokens(api_env) == {_device(api_env, second): TOKEN_OWNER}


def test_a_signed_out_phone_loses_its_token(api_env: ApiEnv) -> None:
    c = api_env.client
    phone_b = api_env.other_installation()
    assert (
        c.post(
            "/v1/installations/join",
            json={"code": _link(api_env, api_env.headers)},
            headers=phone_b,
        ).status_code
        == 200
    )
    b_id = _device(api_env, phone_b)
    _put(api_env, api_env.headers, TOKEN_OWNER)
    _put(api_env, phone_b, TOKEN_PARTNER)
    assert set(_tokens(api_env).values()) == {TOKEN_OWNER, TOKEN_PARTNER}
    # Removing phone B deletes its token and nothing else.
    assert c.delete(f"/v1/me/devices/{b_id}", headers=api_env.headers).status_code == 204
    assert _tokens(api_env) == {str(api_env.installation_id): TOKEN_OWNER}
    assert code(_put(api_env, phone_b, TOKEN_PARTNER, device=b_id)) == "device_removed"
    # A new phone that recovers the person signs out every other phone, tokens included.
    recovery = c.post("/v1/me/recovery-code", headers=api_env.headers).json()["code"]
    phone_c = api_env.other_installation()
    assert c.post("/v1/installations/join", json={"code": recovery}, headers=phone_c).json()[
        "recovered"
    ]
    assert _tokens(api_env) == {}
    _put(api_env, phone_c, TOKEN_THIRD)
    assert list(_tokens(api_env).values()) == [TOKEN_THIRD]


def test_a_token_and_its_deliveries_go_with_the_device_row(pe: PollEnv) -> None:  # noqa: F811
    env = pe.env
    _flight(env)
    _put(env, env.headers, TOKEN_OWNER)
    push = FakePush()
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    background.run_once(pe.engine, pe.client, pe.clock, push)
    assert sql(env, "SELECT count(*) FROM app.flight_alert_delivery")[0][0] == 1
    sql(env, "DELETE FROM app.installation WHERE id = %s", str(env.installation_id))
    assert _tokens(env) == {}
    assert sql(env, "SELECT count(*) FROM app.flight_alert_delivery")[0][0] == 0


def test_the_config_says_whether_the_server_can_send(api_env: ApiEnv) -> None:
    assert api_env.client.get("/v1/config").json()["flight_alerts_available"] is False
    settings = Settings(
        environment="test", token_secret=TEST_SECRET, database_url=api_env.database_url
    )
    with TestClient(create_app(settings, push_sender=FakePush())) as client:
        assert client.get("/v1/config").json()["flight_alerts_available"] is True


# -- who is told, and once ------------------------------------------------------------------------


class Crew:
    """The owner and a partner on one trip with TP 1234, each with a phone that has a token."""

    def __init__(self, pe: PollEnv, **flight: Any) -> None:  # noqa: F811
        self.pe = pe
        self.env = pe.env
        self.partner = self.env.other_installation()
        self.trip, self.leg = _flight(self.env, **flight)
        self.owner_person = str(self.env.installation_id)
        self.partner_person = _share(self.env, self.trip, self.partner)
        self.partner_device = _device(self.env, self.partner)
        _put(self.env, self.env.headers, TOKEN_OWNER)
        _put(self.env, self.partner, TOKEN_PARTNER)
        self.push = FakePush()

    def run(self) -> background.RunReport | None:
        return background.run_once(self.pe.engine, self.pe.client, self.pe.clock, self.push)

    def sweep(self) -> alerts.DeliveryReport:
        return alerts.deliver_pending(self.pe.engine, self.push, self.pe.clock)

    def results(self) -> list[tuple[str, int]]:
        rows = sql(
            self.env,
            "SELECT result, attempts FROM app.flight_alert_delivery ORDER BY event_id, device_id",
        )
        return [(r[0], r[1]) for r in rows]


def test_an_alert_goes_to_each_phone_on_the_flight_once_and_opens_the_day(
    pe: PollEnv,  # noqa: F811
) -> None:
    crew = Crew(pe)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    report = crew.run()
    assert report is not None and report.alerts == 1 and report.pushed == 2
    assert crew.push.tokens() == {TOKEN_OWNER, TOKEN_PARTNER}
    (first, _) = crew.push.sent
    assert first[1].title == "Flight update"
    assert first[1].body == "TP 1234 to Rome: terminal 1, gate D11 · aviationstack"
    assert dict(first[1].data) == {
        "kind": "flight_alert",
        "trip_id": crew.trip["id"],
        "day": "1",
        "item_id": crew.leg["id"],
        "code": "FLIGHT_GATE_ASSIGNED",
    }
    # It stops mattering at the departure: three hours from now.
    assert first[1].ttl_seconds == 3 * 3600
    assert crew.results() == [("sent", 1), ("sent", 1)]

    # The same event is never sent again: not by the next run, a sweep, or another process.
    pe.at(DEPARTURE - 3 * H + M)
    assert crew.run() is not None and crew.sweep().sent == 0 and crew.sweep().considered == 0
    assert len(crew.push.sent) == 2

    # A new event is a new alert for each phone.
    pe.feed.gate = "D14"
    pe.at(DEPARTURE - 90 * M)
    crew.run()
    assert (
        crew.push.bodies()[2:]
        == ["TP 1234 to Rome: gate changed to D14 (was D11) · aviationstack"] * 2
    )
    pe.feed.delay = 35
    pe.at(DEPARTURE - 40 * M)
    crew.run()
    # The provider's clock matches the leg's (a known time basis), so the new time is said.
    assert (
        crew.push.bodies()[4:]
        == ["TP 1234 to Rome is delayed by 35 min, new departure 10:40 Lisbon time · aviationstack"]
        * 2
    )
    assert len(crew.results()) == 6 and {r for r, _ in crew.results()} == {"sent"}


def test_two_sweeps_at_once_send_an_alert_once(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    background.run_once(pe.engine, pe.client, pe.clock)  # the event, with no push yet
    assert crew.push.sent == []
    # A claim taken by another process (or by a run that crashed before FCM answered) is respected.
    event = sql(pe.env, "SELECT id FROM app.flight_event WHERE alert")[0][0]
    sql(
        pe.env,
        "INSERT INTO app.flight_alert_delivery (event_id, device_id, result) VALUES (%s, %s, 'sending')",
        event,
        crew.partner_device,
    )
    assert crew.sweep().sent == 1
    assert crew.push.tokens() == {TOKEN_OWNER}
    assert crew.sweep().sent == 0  # a crashed claim is not sent again
    assert sorted(r for r, _ in crew.results()) == ["sending", "sent"]


def test_only_the_travellers_on_the_flight_are_told(pe: PollEnv) -> None:  # noqa: F811
    me = str(pe.env.installation_id)
    crew = Crew(pe, transport=_other(travellers=[me]))
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    crew.run()
    assert crew.push.tokens() == {TOKEN_OWNER}
    stored = sql(
        pe.env,
        "SELECT transport -> 'flight' -> 'travellers' FROM app.itinerary_item WHERE type = 'transport'",
    )
    assert stored == [([me],)]
    # A traveller who is not (or no longer) a member of the trip is told nothing.
    sql(pe.env, "DELETE FROM app.flight_alert_delivery")
    sql(
        pe.env,
        "UPDATE app.itinerary_item SET transport = jsonb_set(transport, '{flight,travellers}',"
        " to_jsonb(%s::text[])) WHERE type = 'transport'",
        [str(uuid.uuid4())],
    )
    assert crew.sweep().considered == 0
    # No list means every member of the trip.
    sql(
        pe.env,
        "UPDATE app.itinerary_item SET transport = transport #- '{flight,travellers}' WHERE type = 'transport'",
    )
    assert crew.sweep().sent == 2
    assert crew.push.tokens() == {TOKEN_OWNER, TOKEN_PARTNER}


def test_a_person_who_left_the_trip_or_a_phone_without_a_token_gets_nothing(
    pe: PollEnv,  # noqa: F811
) -> None:
    crew = Crew(pe)
    sql(pe.env, "DELETE FROM app.trip_member WHERE person_id = %s", crew.partner_person)
    third = pe.env.other_installation()  # a person who was never on the trip, with a token
    _put(pe.env, third, TOKEN_THIRD)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    crew.run()
    assert crew.push.tokens() == {TOKEN_OWNER}
    # Switching the alerts off on the phone ends them for it.
    assert (
        pe.env.client.delete(
            f"/v1/me/devices/{pe.env.installation_id}/push-token", headers=pe.env.headers
        ).status_code
        == 204
    )
    pe.feed.gate = "D14"
    pe.at(DEPARTURE - 90 * M)
    crew.run()
    assert len(crew.push.sent) == 1


def test_a_trip_marked_as_past_or_a_leg_that_is_gone_sends_nothing(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    background.run_once(pe.engine, pe.client, pe.clock)
    sql(pe.env, "UPDATE app.trip SET status = 'past', archived_at = now()")
    assert crew.sweep().considered == 0 and crew.push.sent == []


def test_a_failed_send_is_tried_again_up_to_three_times(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    background.run_once(pe.engine, pe.client, pe.clock)
    crew.push.answers = ["transient", "transient"]  # both phones fail the first time
    assert crew.sweep().failed == 2
    assert crew.results() == [("failed", 1), ("failed", 1)]
    crew.push.answers = ["sent", "transient"]  # one gets through, one fails again
    report = crew.sweep()
    assert (report.sent, report.failed) == (1, 1)
    assert sorted(crew.results()) == [("failed", 2), ("sent", 2)]
    crew.push.answers = ["transient"]
    assert crew.sweep().failed == 1
    assert sorted(crew.results()) == [("failed", 3), ("sent", 2)]
    before = len(crew.push.sent)
    assert crew.sweep().considered == 0 and len(crew.push.sent) == before  # three is the last


def test_a_service_that_refuses_costs_nothing_and_the_alert_waits(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    background.run_once(pe.engine, pe.client, pe.clock)
    crew.push.refusing = True
    report = crew.sweep()
    assert report.stopped == "paused" and report.sent == 0
    assert crew.results() == []  # no claim is left behind
    crew.push.refusing = False
    assert crew.sweep().sent == 2
    # A retry that is refused gives its attempt back.
    pe.feed.gate = "D14"
    pe.at(DEPARTURE - 90 * M)
    background.run_once(pe.engine, pe.client, pe.clock)
    crew.push.answers = ["transient", "transient"]
    crew.sweep()
    crew.push.refusing = True
    crew.sweep()
    assert [r for r in crew.results() if r[0] != "sent"] == [("failed", 1), ("failed", 1)]


@pytest.mark.parametrize("answer", ["unregistered", "invalid"])
def test_a_token_fcm_no_longer_accepts_is_deleted(pe: PollEnv, answer: PushOutcome) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    background.run_once(pe.engine, pe.client, pe.clock)
    crew.push.answers = [answer, "sent"]  # the owner's phone first (its device id sorts first)
    report = crew.sweep()
    assert report.tokens_removed == 1 and report.sent == 1
    left = _tokens(pe.env)
    assert len(left) == 1
    assert sorted(r for r, _ in crew.results()) == sorted([answer, "sent"])
    # Never tried again, and the phone is no longer a recipient of the next alert.
    pe.feed.gate = "D14"
    pe.at(DEPARTURE - 90 * M)
    crew.run()
    assert len(crew.push.sent) == 3


def test_a_token_sent_again_meanwhile_is_not_deleted_by_an_old_answer(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    sql(
        pe.env,
        "UPDATE app.device_push_token SET token = %s WHERE device_id = %s",
        TOKEN_THIRD,
        str(pe.env.installation_id),
    )
    assert alerts._forget_token(pe.engine, pe.env.installation_id, TOKEN_OWNER) is False
    assert TOKEN_THIRD in _tokens(pe.env).values()
    assert crew.push.sent == []


def test_an_alert_that_no_longer_matters_is_not_sent(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    background.run_once(pe.engine, pe.client, pe.clock)
    # The server was asleep: the flight has left by the time the alert could be sent.
    pe.at(DEPARTURE + 5 * M)
    report = crew.sweep()
    assert report.expired == 2 and report.sent == 0 and crew.push.sent == []
    assert crew.results() == [("expired", 1), ("expired", 1)]


def test_a_cancellation_is_sent_until_twelve_hours_after_the_departure(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.status = "cancelled"
    pe.at(DEPARTURE - 3 * H)
    crew.run()
    assert (
        crew.push.bodies()
        == ["TP 1234 to Rome is shown as cancelled. Check with your airline. · aviationstack"] * 2
    )
    assert {m.ttl_seconds for _, m in crew.push.sent} == {15 * 3600}  # 12 h after the departure
    assert {dict(m.data)["code"] for _, m in crew.push.sent} == {"FLIGHT_CANCELLED"}


def test_departed_and_landed_are_never_sent(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.status, pe.feed.terminal = "active", None
    pe.at(DEPARTURE + 20 * M)
    crew.run()
    assert crew.push.sent == []
    assert sql(pe.env, "SELECT kind, alert FROM app.flight_event") == [("departed", False)]


def test_a_flight_on_two_trips_is_one_alert_per_phone_with_the_first_trip(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    second_trip, _ = _flight(pe.env)  # the owner's other trip holds the same flight
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    crew.run()
    assert len(crew.push.sent) == 2
    owner = next(m for t, m in crew.push.sent if t == TOKEN_OWNER)
    assert dict(owner.data)["trip_id"] in {crew.trip["id"], second_trip["id"]}


def test_with_a_people_list_a_strangers_copy_of_the_flight_is_not_told(pe: PollEnv) -> None:  # noqa: F811
    """Step 7 review: with DETOUR_FLIGHT_STATUS_PERSON_IDS, a stranger who holds the same flight
    on a trip of their own gets no alert from the owner's polling, and costs no push."""
    crew = Crew(pe)
    stranger = replace(pe.env, headers=pe.env.other_installation())
    _flight(stranger)
    _put(pe.env, stranger.headers, TOKEN_THIRD)
    owner = frozenset({uuid.UUID(crew.owner_person)})
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    report = background.run_once(pe.engine, pe.client, pe.clock, crew.push, allowed=owner)
    assert report is not None and report.pushed == 2
    assert crew.push.tokens() == {TOKEN_OWNER, TOKEN_PARTNER}  # the partner shares the trip
    # Without the list the stranger's trip is a trip like any other.
    pe.feed.gate = "D14"
    pe.at(DEPARTURE - 90 * M)
    crew.run()
    assert TOKEN_THIRD in {t for t, _ in crew.push.sent[2:]}


# -- "Refresh now" and the poller's wiring --------------------------------------------------------


def test_a_refresh_that_sees_a_change_alerts_the_people_on_the_flight(api_env: ApiEnv) -> None:
    provider, clock, push = (
        Provider(),
        StatusClock(STATUS_DEPARTURE - timedelta(hours=1)),
        FakePush(),
    )
    settings = Settings(
        environment="test",
        token_secret=TEST_SECRET,
        database_url=api_env.database_url,
        rate_limit_enabled=False,
        aviationstack_key=SecretStr(KEY),
        aviationstack_min_interval_seconds=0,
    )
    app = create_app(
        settings,
        aviationstack_transport=httpx.MockTransport(provider),
        clock=clock,
        file_store=MemoryImageStore(),
        push_sender=push,
    )
    with TestClient(app) as client:
        trip, leg = _flight(api_env)
        assert _put(api_env, api_env.headers, TOKEN_OWNER).status_code == 204
        r = client.post(
            f"/v1/trips/{trip['id']}/flights/{leg['id']}/status/refresh", headers=api_env.headers
        )
        assert r.status_code == 200, r.text
    # The provider's answer has gate D11 and a 35-minute delay: two alerts for the one phone.
    assert len(push.sent) == 2
    assert any("TP 1234 to Rome: " in b and "gate D11" in b for b in push.bodies())
    assert any("TP 1234 to Rome is delayed by 35 min" in b for b in push.bodies())
    assert push.tokens() == {TOKEN_OWNER}


def test_the_poller_task_sends_through_the_sender_it_is_given(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    settings = pe.settings
    app = create_app(
        settings,
        aviationstack_transport=httpx.MockTransport(pe.feed),
        clock=pe.clock,
        file_store=MemoryImageStore(),
        push_sender=crew.push,
        flight_poller=True,
        flight_poller_interval=3600,
    )
    with TestClient(app):
        for _ in range(100):
            if len(crew.push.sent) >= 2:
                break
            time.sleep(0.05)
        assert app.state.push is crew.push
    assert crew.push.tokens() == {TOKEN_OWNER, TOKEN_PARTNER}


def test_without_a_sender_the_poller_records_alerts_and_sends_none(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    report = background.run_once(pe.engine, pe.client, pe.clock)
    assert report is not None and report.alerts == 1 and report.pushed == 0
    assert crew.push.sent == []
    assert sql(pe.env, "SELECT count(*) FROM app.flight_alert_delivery")[0][0] == 0


def test_a_sweep_with_no_events_or_a_disabled_sender_does_nothing(pe: PollEnv) -> None:  # noqa: F811
    crew = Crew(pe)
    assert crew.sweep() == alerts.DeliveryReport()
    off = FakePush()
    off.enabled = False
    assert alerts.deliver_pending(pe.engine, off, pe.clock) == alerts.DeliveryReport()
    assert alerts.deliver_pending(pe.engine, None, pe.clock) == alerts.DeliveryReport()

    # An error in a sweep is logged by class and never raised into the poller or a response.
    class Broken(FakePush):
        def send(self, token: str, message: PushMessage) -> PushOutcome:
            raise RuntimeError(f"boom {token}")

    pe.feed.gate = "D11"
    pe.at(DEPARTURE - 3 * H)
    background.run_once(pe.engine, pe.client, pe.clock)
    assert alerts.deliver_safely(pe.engine, Broken(), pe.clock).stopped == "error"


def test_the_clock_helper_reads_the_departure_zone() -> None:
    instant = datetime(2027, 1, 15, 10, 40, tzinfo=UTC)
    assert alerts.clock_in("Europe/Rome", instant) == "11:40"
    assert alerts.clock_in("Not/AZone", instant) is None and alerts.clock_in(None, instant) is None
