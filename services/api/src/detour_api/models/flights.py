"""What the API says about a flight's status (ADR 036, step 4).

The snapshot is the adapter's own parsed record (``adapters/aviationstack.py``): the status word,
terminals, gates, delays, the provider's times as received and which clock they are on. Nothing
is added to it here, and anything the provider did not give stays ``null``: the app shows it as
"not known yet" (hard constraint 5).
"""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from detour_api.adapters.aviationstack import FlightStatus
from detour_api.models.common import ErrorBody

ProviderProblem = Literal["not_set_up", "stopped", "quota", "paused"]


class FlightStatusView(BaseModel):
    """The cached status of one flight leg, read at once: reading never waits on the provider."""

    item_id: uuid.UUID
    state: Literal["found", "not_yet_available", "not_fetched"] = Field(
        description="found: the snapshot is the provider's last answer. not_yet_available: it was "
        "asked and did not have the flight (yet). not_fetched: it was never asked"
    )
    snapshot: FlightStatus | None = Field(description="Null unless state is found")
    fetched_at: datetime | None = Field(
        description="When the provider was last asked, also when it had nothing; null if never"
    )
    source: Literal["aviationstack"] = Field(
        default="aviationstack", description="Where every value in the snapshot came from"
    )
    stale: bool = Field(
        description="The value is more than 30 minutes past the check that should have replaced "
        "it (ADR 036, decision 11): show it as 'last known', not 'updated'"
    )
    refreshable: bool = Field(
        description="A Refresh now would be made: within 6 hours of the departure, the cache "
        "older than 15 minutes, the budget not spent and the provider not stopped"
    )
    budget_exhausted_until: date | None = Field(
        description="The month's budget (a rolling 31 days) or the day's is spent: the first UTC "
        "day a call is allowed again. Null while a call is allowed"
    )
    provider_problem: ProviderProblem | None = Field(
        description="Why a call would not be made now, as this server knows it without calling: "
        "not_set_up (no key), stopped (the provider refused the key or account), quota (it said "
        "its limit is reached), paused (it kept failing). Null when none is known"
    )


class FlightStatusErrorBody(ErrorBody):
    reason: str | None = Field(
        default=None,
        description="Why: too_early, too_late, no_departure (409 refresh_not_allowed); "
        "not_set_up (no key, or a trip outside DETOUR_FLIGHT_STATUS_PERSON_IDS), busy, paced, "
        "paused, quota, stopped, database, rate_limited, timeout, network, http_error, "
        "bad_response (503 flight_status_unavailable)",
    )
    retry_after_seconds: int | None = Field(
        default=None, description="When the provider or the pacing says to wait, in seconds"
    )
    budget_exhausted_until: date | None = Field(
        default=None,
        description="With 409 flight_budget_exhausted: the first day a call is allowed",
    )
