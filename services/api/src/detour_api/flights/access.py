"""Whose flights may use flight status (security and privacy review of steps 3 to 6, plan step 7).

The provider's 100 calls a month (ADR 036) and the shared cache of a flight serve the whole server,
and anyone who learns the API's address can register an installation, make a trip and add a
flight. Without a limit on *whose* flights count, a stranger could spend the month's calls, or hold
the owner's flight with another departure airport or time and so change what is asked and when an
alert is still sent, or read from the cache that someone on Detour is on a given flight.

``DETOUR_FLIGHT_STATUS_PERSON_IDS`` names the people whose trips may use it (the owner and the
partner). When it is set, only a trip one of them is a member of is polled, refreshed, read from
the cache and alerted; for any other trip the feature reads as not set up. When it is empty, every
trip may use it, as before the review (``docs/security.md`` says so).
"""

import uuid
from collections.abc import Set

from sqlalchemy import Connection, text

# The poller and the alerts keep only the allowed trips (alias ``t``) with this filter, written
# out in each query so that no SQL is put together from strings:
#   AND (:everyone OR EXISTS (SELECT 1 FROM app.trip_member am
#        WHERE am.trip_id = t.id AND am.person_id = ANY(CAST(:allowed AS uuid[]))))


def params(people: Set[uuid.UUID]) -> dict[str, object]:
    """The values the filter above binds."""
    return {"everyone": not people, "allowed": sorted(people)}


def trip_allowed(conn: Connection, trip_id: uuid.UUID, people: Set[uuid.UUID]) -> bool:
    """May this trip's flights use flight status?"""
    if not people:
        return True
    return bool(
        conn.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM app.trip_member"
                " WHERE trip_id = :t AND person_id = ANY(:allowed))"
            ),
            {"t": trip_id, "allowed": sorted(people)},
        ).scalar_one()
    )
