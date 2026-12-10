"""Flight events and the poller's bookkeeping (ADR 037, step 5 of the flight plan).

``app.flight_event`` holds what the poller (and "Refresh now") saw change in a flight: a departure
gate assigned or changed, the departure delay moved by 15 minutes or more, the flight cancelled,
diverted, departed or landed. Each row says whether it is an alert (``alert``): a change seen after
the moment it was about (a gate after take-off), and departed and landed (owner decision 2), are
recorded and never sent. Step 6 sends the alerts; this migration only stores them.

``app.flight_status`` gains what the poller needs to keep its promises across restarts:

* ``polls``: how many scheduled calls the poller has made for the flight, so a flight never costs
  more than the six checks of ADR 036 decision 8, however its estimates move;
* ``last_attempt_at``: when a call for it was last made, answered or not, so a failed check is one
  attempt and not one a minute (ADR 036 decision 9);
* ``result = 'pending'``: a call was made and failed before any answer was ever stored. Such a row
  has no ``fetched_at`` and reads as "never fetched".

An event belongs to its flight's row and is deleted with it (7 days after the arrival, or when no
leg refers to the flight). No foreign key leaves ``app``.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
ALTER TABLE app.flight_status
    ADD COLUMN polls smallint NOT NULL DEFAULT 0 CHECK (polls BETWEEN 0 AND 100),
    ADD COLUMN last_attempt_at timestamptz,
    ALTER COLUMN fetched_at DROP NOT NULL,
    DROP CONSTRAINT flight_status_result_check,
    ADD CONSTRAINT flight_status_result_check
        CHECK (result IN ('found', 'not_yet_available', 'pending')),
    ADD CONSTRAINT flight_status_pending_check CHECK ((result = 'pending') = (fetched_at IS NULL));
COMMENT ON COLUMN app.flight_status.polls IS
    'Scheduled calls the poller made for this flight (ADR 037); "Refresh now" is not counted.';
COMMENT ON COLUMN app.flight_status.last_attempt_at IS
    'When a call for this flight was last made, answered or not: one attempt per check.';

CREATE TABLE app.flight_event (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    carrier        text NOT NULL,
    number         text NOT NULL,
    departure_date date NOT NULL,
    kind           text NOT NULL CHECK (kind IN ('gate_assigned', 'gate_changed', 'delay_changed',
                                                 'cancelled', 'diverted', 'departed', 'landed')),
    value          text CHECK (value IS NULL OR length(value) <= 12),
    previous       text CHECK (previous IS NULL OR length(previous) <= 12),
    terminal       text CHECK (terminal IS NULL OR length(terminal) <= 12),
    observed_at    timestamptz NOT NULL,
    detected_at    timestamptz NOT NULL,
    alert          boolean NOT NULL,
    FOREIGN KEY (carrier, number, departure_date)
        REFERENCES app.flight_status (carrier, number, departure_date) ON DELETE CASCADE,
    UNIQUE (carrier, number, departure_date, kind, observed_at),
    CHECK (alert = false OR kind NOT IN ('departed', 'landed'))
);
CREATE INDEX flight_event_flight_idx ON app.flight_event (carrier, number, departure_date, id);
COMMENT ON TABLE app.flight_event IS
    'Changes seen in a flight''s status (ADR 037): one row per kind per snapshot; alert = false is recorded, never sent.';
"""
    )


def downgrade() -> None:
    op.execute(
        """
DROP TABLE app.flight_event;
DELETE FROM app.flight_status WHERE result = 'pending';
ALTER TABLE app.flight_status
    DROP CONSTRAINT flight_status_pending_check,
    DROP CONSTRAINT flight_status_result_check,
    ADD CONSTRAINT flight_status_result_check CHECK (result IN ('found', 'not_yet_available')),
    ALTER COLUMN fetched_at SET NOT NULL,
    DROP COLUMN last_attempt_at,
    DROP COLUMN polls;
"""
    )
