"""What changed in a flight, and the events that record it (ADR 037, decisions 3 to 5).

A new snapshot is compared with what the flight's earlier events already say, the **memory**:
the last departure gate recorded, the last delay recorded (0 at the start) and the statuses already
seen. Comparing with the memory rather than with the previous snapshot keeps two promises:

* a gate that disappears from one answer and comes back is not a new gate;
* a delay that creeps up by 10 minutes at a time is recorded once it has moved 15 minutes from the
  last one recorded, and a delay that goes back to 0 is "now on time".

The kinds (``app.flight_event.kind``):

* ``gate_assigned``: a departure gate where none was recorded;
* ``gate_changed``: a departure gate other than the one recorded;
* ``delay_changed``: the departure delay is 15 minutes or more away from the one recorded;
* ``cancelled``, ``diverted``: the status became that value;
* ``departed``, ``landed``: the status became ``active`` or ``landed``. Recorded, never alerted
  (owner decision 2 of ADR 037).

**No alert for a moment already past** (decision 3): a gate or delay change seen once the flight has
left (the provider says so, or its expected departure has come) is recorded with ``alert = false``,
and so is a cancellation or diversion seen more than 12 hours after the scheduled departure, when
an alert sent then would already have expired (decision 9).

Events are written in the transaction that stores the snapshot, and are unique per kind and
snapshot, so storing the same answer twice writes nothing twice.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import Connection, text

from detour_api.adapters.aviationstack import FlightStatus

EventKind = Literal[
    "gate_assigned", "gate_changed", "delay_changed", "cancelled", "diverted", "departed", "landed"
]
GATE_KINDS: frozenset[str] = frozenset({"gate_assigned", "gate_changed"})
STATUS_KINDS: dict[str, EventKind] = {
    "cancelled": "cancelled",
    "diverted": "diverted",
    "active": "departed",
    "landed": "landed",
}
NEVER_ALERTED: frozenset[str] = frozenset({"departed", "landed"})
# The provider says the flight has left.
LEFT: frozenset[str] = frozenset({"active", "landed", "diverted"})
DELAY_STEP_MINUTES = 15
# A cancelled or diverted alert expires this long after the scheduled departure (decision 9).
STATUS_ALERT_FOR = timedelta(hours=12)


@dataclass(frozen=True)
class Memory:
    """What the flight's events already say."""

    gate: str | None = None
    delay: int = 0
    statuses: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Change:
    kind: EventKind
    value: str | None
    previous: str | None
    terminal: str | None
    alert: bool


def detect(
    memory: Memory,
    snapshot: FlightStatus,
    *,
    now: datetime,
    expected_departure: datetime,
    scheduled_departure: datetime,
) -> list[Change]:
    """The changes ``snapshot`` shows against ``memory``. ``expected_departure`` is when the flight
    leaves as best known (with this snapshot's delay); ``scheduled_departure`` is the leg's own."""
    left = snapshot.status in LEFT or now >= expected_departure
    out: list[Change] = []
    gate = snapshot.departure.gate
    if gate is not None and gate != memory.gate:
        out.append(
            Change(
                "gate_assigned" if memory.gate is None else "gate_changed",
                gate,
                memory.gate,
                snapshot.departure.terminal,
                alert=not left,
            )
        )
    delay = snapshot.departure.delay_minutes
    if delay is not None and abs(delay - memory.delay) >= DELAY_STEP_MINUTES:
        out.append(Change("delay_changed", str(delay), str(memory.delay), None, alert=not left))
    kind = STATUS_KINDS.get(snapshot.status)
    if kind is not None and kind not in memory.statuses:
        alert = kind not in NEVER_ALERTED and now < scheduled_departure + STATUS_ALERT_FOR
        out.append(Change(kind, None, None, None, alert=alert))
    return out


def remember(events: Sequence[tuple[str, str | None]]) -> Memory:
    """The memory from a flight's events (``kind``, ``value``), oldest first."""
    gate: str | None = None
    delay = 0
    statuses: set[str] = set()
    for kind, value in events:
        if kind in GATE_KINDS:
            gate = value
        elif kind == "delay_changed" and value is not None:
            delay = int(value)
        else:
            statuses.add(kind)
    return Memory(gate, delay, frozenset(statuses))


def load_memory(conn: Connection, carrier: str, number: str, departure_date: date) -> Memory:
    rows = conn.execute(
        text(
            "SELECT kind, value FROM app.flight_event"
            " WHERE carrier = :c AND number = :n AND departure_date = :d ORDER BY id"
        ),
        {"c": carrier, "n": number, "d": departure_date},
    ).all()
    return remember([(r[0], r[1]) for r in rows])


def write(
    conn: Connection,
    carrier: str,
    number: str,
    departure_date: date,
    changes: Sequence[Change],
    *,
    observed_at: datetime,
    detected_at: datetime,
) -> list[Change]:
    """Insert the events; one of a kind per snapshot. Returns those that were new."""
    written: list[Change] = []
    for change in changes:
        result = conn.execute(
            text(
                "INSERT INTO app.flight_event (carrier, number, departure_date, kind, value,"
                " previous, terminal, observed_at, detected_at, alert)"
                " VALUES (:c, :n, :d, :k, :v, :p, :t, :o, :at, :a)"
                " ON CONFLICT (carrier, number, departure_date, kind, observed_at) DO NOTHING"
            ),
            {
                "c": carrier,
                "n": number,
                "d": departure_date,
                "k": change.kind,
                "v": change.value,
                "p": change.previous,
                "t": change.terminal,
                "o": observed_at,
                "at": detected_at,
                "a": change.alert,
            },
        )
        if result.rowcount:
            written.append(change)
    return written
