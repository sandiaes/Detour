"""Flight status cache (ADR 036, step 3 of the flight plan).

One row per flight, however many trips or people hold it: the key is the airline code, the flight
number and the flight's local departure date, as typed in a flight leg (ADR 035). The row holds
what aviationstack last said, already parsed and cut down to the fields ADR 036 decision 5 lists
(the raw response is never stored), when it was fetched, and when the poller (ADR 037) should look
again. ``result = 'not_yet_available'`` records a call that found no matching flight, so the same
question is not asked twice.

It is user-facing data from a provider, so it lives in ``app`` and carries its source and the note
on its terms in every row (data-model.md, section 5). It has no foreign key into ``geo`` (a test
enforces that for every table) and none into a trip: a flight is kept until 7 days after its
scheduled arrival or until no leg refers to it, and that is the poller's job, not a cascade.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
CREATE TABLE app.flight_status (
    carrier        text NOT NULL CHECK (carrier ~ '^[A-Z0-9]{2}$'),
    number         text NOT NULL CHECK (number ~ '^[0-9]{1,4}[A-Z]?$'),
    departure_date date NOT NULL,
    result         text NOT NULL CHECK (result IN ('found', 'not_yet_available')),
    snapshot       jsonb,
    fetched_at     timestamptz NOT NULL,
    next_check_at  timestamptz,
    retain_until   timestamptz NOT NULL,
    source         text NOT NULL DEFAULT 'aviationstack' CHECK (source = 'aviationstack'),
    source_note    text NOT NULL DEFAULT
        'aviationstack (APILayer), Free plan, personal use; terms read 2026-12-09 (ADR 036); not to be redistributed',
    PRIMARY KEY (carrier, number, departure_date),
    CHECK ((result = 'found') = (snapshot IS NOT NULL)),
    CHECK (snapshot IS NULL OR jsonb_typeof(snapshot) = 'object')
);
CREATE INDEX flight_status_due_idx ON app.flight_status (next_check_at)
    WHERE next_check_at IS NOT NULL;
CREATE INDEX flight_status_retain_idx ON app.flight_status (retain_until);
COMMENT ON TABLE app.flight_status IS
    'The last parsed aviationstack answer for one flight on one local departure date (ADR 036).';
COMMENT ON COLUMN app.flight_status.snapshot IS
    'FlightStatus as parsed by adapters/aviationstack.py: no raw response, no live position.';
"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE app.flight_status")
