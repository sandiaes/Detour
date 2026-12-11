"""Flight alerts: who gets an event, the words of it, and sending it once (ADR 037, step 6).

An alert is an ``app.flight_event`` row with ``alert = true`` (:mod:`detour_api.flights.changes`).
This module turns those rows into pushes:

* **Recipients** (decisions 6 and 7). The people in the leg's ``travellers`` (every member of the
  trip when the list is absent) who are members of the trip *now*, then each of their phones that
  has a push token (the token exists only while "Flight alerts on this phone" is on). A person who
  has left a trip receives nothing more. A flight held by legs of several trips is one alert per
  phone, with the trip it first qualifies for.
* **Words** (decision 13). Fixed templates only, in English, built from the flight code, the leg's
  *To* name, the gate and the delay. Nothing is generated, translated or looked up (hard
  constraint 1). Every body ends with the provider's name.
* **Once** (decision 5). ``app.flight_alert_delivery`` has one row per (event, phone), claimed
  *before* FCM is asked. A crash between the claim and the answer leaves the claim and the alert is
  not sent again; a temporary failure (``failed``) is tried again by the next run, up to three
  attempts, while the alert still matters. Two processes racing for one alert cannot both claim it.
* **Expiry** (decision 9). Gate and delay alerts stop mattering at the departure, cancelled and
  diverted alerts 12 hours after the scheduled departure: the message's time-to-live is that long,
  and an alert found past it is marked ``expired`` and not sent.
* **Tokens.** FCM answering UNREGISTERED, or INVALID_ARGUMENT for the fixed valid message, deletes
  the token (decision 10).

Nothing here logs a token, a flight code, a trip or a person: only counts.
"""

import uuid
from collections.abc import Callable, Set
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import structlog
from pydantic import ValidationError
from sqlalchemy import Connection, Engine, text

from detour_api.adapters.fcm import PushMessage, PushSender
from detour_api.flights import access, changes, schedule, tracking
from detour_api.flights import times as flight_times
from detour_api.models.trips import TransportInfo

log = structlog.get_logger("detour.flights.alerts")

TITLE = "Flight update"
SOURCE_SUFFIX = " · aviationstack"
# The Android channel the app creates when the switch is turned on (adapters/fcm.py).
KIND = "flight_alert"
# A temporary failure is tried again at most this many times in all.
MAX_ATTEMPTS = 3
# Events older than this are never looked at again (the longest an alert can matter is a 3 h
# lead-up plus the 12 h of a cancellation).
LOOKBACK = timedelta(hours=24)
# How long after the scheduled departure a cancelled or diverted alert still matters.
STATUS_ALERT_FOR = changes.STATUS_ALERT_FOR
# FCM may be given a time-to-live of 0; below this an alert is not worth sending.
MIN_TTL_SECONDS = 60


# -- the words -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class AlertText:
    code: str
    title: str
    body: str


def flight_label(carrier: str | None, number: str | None) -> str:
    """ "TP 1234", or "your flight" without both."""
    return f"{carrier} {number}" if carrier and number else "your flight"


def alert_text(
    kind: str,
    *,
    flight: str,
    city: str,
    value: str | None,
    previous: str | None,
    terminal: str | None,
    new_departure: str | None,
    departure_city: str | None,
) -> AlertText | None:
    """The fixed text of an event, or ``None`` for a kind that is never alerted. ``new_departure``
    is a clock time such as "10:40" and is given only when the provider's clock is known."""
    head = f"{flight} to {city}"
    if kind == "gate_assigned" and value:
        where = f"terminal {terminal}, gate {value}" if terminal else f"gate {value}"
        return _text("FLIGHT_GATE_ASSIGNED", f"{head}: {where}")
    if kind == "gate_changed" and value:
        was = f" (was {previous})" if previous else ""
        return _text("FLIGHT_GATE_CHANGED", f"{head}: gate changed to {value}{was}")
    if kind == "delay_changed" and value is not None:
        minutes = int(value)
        earlier = int(previous) if previous is not None else 0
        if minutes <= 0:
            return _text("FLIGHT_ON_TIME", f"{head} is now expected on time")
        if minutes < earlier:
            return _text("FLIGHT_DELAY_REDUCED", f"{head}: delay now {minutes} min")
        when = ""
        if new_departure is not None:
            zone = f" {departure_city} time" if departure_city else ""
            when = f", new departure {new_departure}{zone}"
        return _text("FLIGHT_DELAYED", f"{head} is delayed by {minutes} min{when}")
    if kind == "cancelled":
        return _text("FLIGHT_CANCELLED", f"{head} is shown as cancelled. Check with your airline.")
    if kind == "diverted":
        return _text("FLIGHT_DIVERTED", f"{head} is shown as diverted. Check with your airline.")
    return None


def _text(code: str, body: str) -> AlertText:
    return AlertText(code, TITLE, body + SOURCE_SUFFIX)


# -- the legs and the people ---------------------------------------------------------------------


@dataclass(frozen=True)
class AlertLeg:
    item_id: uuid.UUID
    trip_id: uuid.UUID
    day: int  # 1-based day of the plan: where a tap goes
    carrier: str
    number: str
    from_name: str
    to_name: str
    departure_at: datetime
    departure_tz: str | None
    travellers: tuple[uuid.UUID, ...] | None


def legs_of(
    conn: Connection,
    carrier: str,
    number: str,
    departure_date: date,
    allowed: Set[uuid.UUID] = frozenset(),
) -> list[AlertLeg]:
    """The legs of trips that are not past that hold this flight on this local date: the plan the
    trip shows first, then by id. A leg with no departure instant is not here, nor, with
    ``allowed``, a leg of a trip none of those people is on (``flights/access.py``)."""
    rows = conn.execute(
        text(
            "SELECT i.id, t.id, d.day_index, i.start_time, i.duration_minutes, i.transport, d.date"
            " FROM app.itinerary_item i"
            " JOIN app.itinerary_day d ON d.id = i.day_id"
            " JOIN app.itinerary it ON it.id = d.itinerary_id"
            " JOIN app.trip t ON t.id = it.trip_id"
            " WHERE t.status = 'active' AND i.type = 'transport'"
            " AND i.transport ->> 'mode' = 'flight'"
            " AND i.transport -> 'flight' ->> 'carrier' = :c"
            " AND i.transport -> 'flight' ->> 'number' = :n"
            " AND d.date = :d"
            # flights/access.py: only the trips of DETOUR_FLIGHT_STATUS_PERSON_IDS, when set
            " AND (:everyone OR EXISTS (SELECT 1 FROM app.trip_member am"
            " WHERE am.trip_id = t.id AND am.person_id = ANY(CAST(:allowed AS uuid[]))))"
            " ORDER BY (it.id = t.selected_itinerary_id) DESC, t.id, i.id"
        ),
        {"c": carrier, "n": number, "d": departure_date, **access.params(allowed)},
    ).all()
    out: list[AlertLeg] = []
    for item_id, trip_id, day_index, start, minutes, transport, day in rows:
        try:
            info = flight_times.annotate(TransportInfo(**transport), day, start, minutes)
        except (ValidationError, TypeError):
            continue
        flight = info.flight
        if flight is None or flight.departure_at is None:
            continue
        out.append(
            AlertLeg(
                item_id=item_id,
                trip_id=trip_id,
                day=int(day_index),
                carrier=carrier,
                number=number,
                from_name=info.from_name,
                to_name=info.to_name,
                departure_at=flight.departure_at,
                departure_tz=flight.departure_tz,
                travellers=None if flight.travellers is None else tuple(flight.travellers),
            )
        )
    return out


@dataclass(frozen=True)
class Recipient:
    device_id: uuid.UUID
    token: str
    leg: AlertLeg


def recipients_of(conn: Connection, legs: list[AlertLeg]) -> list[Recipient]:
    """The phones to tell, each once, with the leg (and so the trip and day) a tap opens."""
    chosen: dict[uuid.UUID, AlertLeg] = {}  # person -> the first leg they are on
    for leg in legs:
        members = {
            r[0]
            for r in conn.execute(
                text("SELECT person_id FROM app.trip_member WHERE trip_id = :t"),
                {"t": leg.trip_id},
            ).all()
        }
        people = members if leg.travellers is None else members & set(leg.travellers)
        for person in people:
            chosen.setdefault(person, leg)
    if not chosen:
        return []
    rows = conn.execute(
        text(
            "SELECT i.id, i.person_id, p.token FROM app.installation i"
            " JOIN app.device_push_token p ON p.device_id = i.id"
            " WHERE i.person_id = ANY(:people) AND i.revoked_at IS NULL"
            " ORDER BY i.id"
        ),
        {"people": list(chosen)},
    ).all()
    return [Recipient(device_id=r[0], token=r[2], leg=chosen[r[1]]) for r in rows]


# -- one event -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    id: int
    carrier: str
    number: str
    departure_date: date
    kind: str
    value: str | None
    previous: str | None
    terminal: str | None


def recent_alerts(conn: Connection, now: datetime) -> list[Event]:
    rows = conn.execute(
        text(
            "SELECT id, carrier, number, departure_date, kind, value, previous, terminal"
            " FROM app.flight_event WHERE alert AND detected_at >= :since ORDER BY id"
        ),
        {"since": now - LOOKBACK},
    ).all()
    return [Event(*r) for r in rows]


def expires_at(event: Event, leg: AlertLeg, snapshot_departure: datetime | None) -> datetime:
    """When the alert stops mattering: the departure (as best known) for a gate or a delay, 12 hours
    after the scheduled departure for a cancellation or a diversion."""
    if event.kind in ("cancelled", "diverted"):
        return leg.departure_at + STATUS_ALERT_FOR
    return snapshot_departure or leg.departure_at


def clock_in(zone: str | None, instant: datetime) -> str | None:
    if zone is None:
        return None
    try:
        return instant.astimezone(ZoneInfo(zone)).strftime("%H:%M")
    except (ValueError, OSError, KeyError):
        return None


@dataclass(frozen=True)
class DeliveryReport:
    considered: int = 0  # (event, phone) pairs taken for sending in this call
    sent: int = 0
    failed: int = 0
    expired: int = 0
    tokens_removed: int = 0
    stopped: str | None = None  # why sending stopped early (the service was refusing)


_CLAIM = (
    "INSERT INTO app.flight_alert_delivery (event_id, device_id, result)"
    " VALUES (:e, :d, 'sending') ON CONFLICT (event_id, device_id) DO NOTHING RETURNING attempts"
)
# A temporary failure is claimed again; anything else already has its answer.
_RECLAIM = (
    "UPDATE app.flight_alert_delivery SET result = 'sending', attempts = attempts + 1,"
    " claimed_at = now() WHERE event_id = :e AND device_id = :d"
    " AND result = 'failed' AND attempts < :max RETURNING attempts"
)
_SETTLE = (
    "UPDATE app.flight_alert_delivery SET result = :r,"
    " sent_at = CASE WHEN :r = 'sent' THEN now() END WHERE event_id = :e AND device_id = :d"
)


def _claim(engine: Engine, event_id: int, device_id: uuid.UUID) -> int | None:
    """Take the (event, phone) pair for sending; ``None`` if it was taken or is settled."""
    key = {"e": event_id, "d": device_id}
    with engine.begin() as conn:
        row = conn.execute(text(_CLAIM), key).first()
        if row is None:
            row = conn.execute(text(_RECLAIM), {**key, "max": MAX_ATTEMPTS}).first()
    return None if row is None else int(row[0])


def _settle(engine: Engine, event_id: int, device_id: uuid.UUID, result: str) -> None:
    with engine.begin() as conn:
        conn.execute(text(_SETTLE), {"e": event_id, "d": device_id, "r": result})


def _release(engine: Engine, event_id: int, device_id: uuid.UUID, attempts: int) -> None:
    """Nothing was sent after all (the service refused before a call): the claim is given back."""
    key = {"e": event_id, "d": device_id}
    with engine.begin() as conn:
        if attempts <= 1:
            conn.execute(
                text(
                    "DELETE FROM app.flight_alert_delivery"
                    " WHERE event_id = :e AND device_id = :d AND result = 'sending'"
                ),
                key,
            )
        else:
            conn.execute(
                text(
                    "UPDATE app.flight_alert_delivery SET result = 'failed',"
                    " attempts = attempts - 1 WHERE event_id = :e AND device_id = :d"
                    " AND result = 'sending'"
                ),
                key,
            )


def _forget_token(engine: Engine, device_id: uuid.UUID, token: str) -> bool:
    """Delete a token FCM no longer accepts, unless the phone has sent a new one meanwhile."""
    with engine.begin() as conn:
        return bool(
            conn.execute(
                text("DELETE FROM app.device_push_token WHERE device_id = :d AND token = :t"),
                {"d": device_id, "t": token},
            ).rowcount
        )


def deliver_pending(
    engine: Engine,
    sender: PushSender | None,
    clock: Callable[[], datetime],
    *,
    allowed: Set[uuid.UUID] = frozenset(),
) -> DeliveryReport:
    """Send every alert that has not gone to its phones yet. Safe to call from anywhere, at any
    time and from several processes: a claim per (event, phone) keeps each alert to one send."""
    if sender is None or not sender.enabled:
        return DeliveryReport()
    now = clock()
    with engine.begin() as conn:
        events = recent_alerts(conn, now)
    if not events:
        return DeliveryReport()
    considered = sent = failed = expired = removed = 0
    stopped: str | None = None
    for event in events:
        with engine.begin() as conn:
            legs = legs_of(conn, event.carrier, event.number, event.departure_date, allowed)
            recipients = recipients_of(conn, legs) if legs else []
            tracked = tracking.load(conn, event.carrier, event.number, event.departure_date)
        snapshot = tracked.status if tracked is not None else None
        if not recipients or snapshot is None:
            continue
        for recipient in recipients:
            leg = recipient.leg
            expiry = expires_at(
                event,
                leg,
                schedule.expected_departure(leg.departure_at, snapshot, leg.departure_tz),
            )
            attempts = _claim(engine, event.id, recipient.device_id)
            if attempts is None:
                continue
            considered += 1
            ttl = int((expiry - now).total_seconds())
            new_departure = None
            if (
                event.kind == "delay_changed"
                and event.value is not None
                and snapshot.time_basis != "unknown"
            ):
                new_departure = clock_in(
                    leg.departure_tz, leg.departure_at + timedelta(minutes=int(event.value))
                )
            words = alert_text(
                event.kind,
                flight=flight_label(leg.carrier, leg.number),
                city=leg.to_name,
                value=event.value,
                previous=event.previous,
                terminal=event.terminal,
                new_departure=new_departure,
                departure_city=leg.from_name,
            )
            if ttl < MIN_TTL_SECONDS or words is None:
                _settle(engine, event.id, recipient.device_id, "expired")
                expired += 1
                continue
            outcome = sender.send(
                recipient.token,
                PushMessage(
                    title=words.title,
                    body=words.body,
                    data={
                        "kind": KIND,
                        "trip_id": str(leg.trip_id),
                        "day": str(leg.day),
                        "item_id": str(leg.item_id),
                        "code": words.code,
                    },
                    ttl_seconds=ttl,
                ),
            )
            if outcome == "refused":
                _release(engine, event.id, recipient.device_id, attempts)
                stopped = sender.problem() or "refused"
                break
            if outcome == "sent":
                _settle(engine, event.id, recipient.device_id, "sent")
                sent += 1
            elif outcome in ("unregistered", "invalid"):
                _settle(engine, event.id, recipient.device_id, outcome)
                removed += int(_forget_token(engine, recipient.device_id, recipient.token))
            else:
                _settle(engine, event.id, recipient.device_id, "failed")
                failed += 1
        if stopped is not None:
            break
    # Counts only: no token, no flight, no trip, no person.
    if considered:
        log.info(
            "flight_alerts_delivered",
            considered=considered,
            sent=sent,
            failed=failed,
            expired=expired,
            tokens_removed=removed,
            stopped=stopped,
        )
    return DeliveryReport(considered, sent, failed, expired, removed, stopped)


def deliver_safely(
    engine: Engine,
    sender: PushSender | None,
    clock: Callable[[], datetime],
    *,
    allowed: Set[uuid.UUID] = frozenset(),
) -> DeliveryReport:
    """:func:`deliver_pending` that never raises: it runs in the poller and after a response, where
    an error must not stop the poller or leave a traceback in a log (it could quote a request)."""
    try:
        return deliver_pending(engine, sender, clock, allowed=allowed)
    except Exception as exc:
        # Only the class: an error's text can carry a URL, a query or a token.
        log.warning("flight_alerts_failed", error=type(exc).__name__)
        return DeliveryReport(stopped="error")
