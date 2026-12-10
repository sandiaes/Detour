"""Push tokens and alert deliveries (ADR 037, step 6 of the flight plan).

``app.device_push_token`` holds the FCM registration token of a phone that switched "Flight alerts
on this phone" on: one per device, and a token belongs to one device only (a unique index: if the
same token is saved for another device, the earlier row goes). It is deleted with the device
(``ON DELETE CASCADE``, and by the code that signs a phone out), and when FCM answers that the
token is no longer valid. No foreign key leaves ``app``.

``app.flight_alert_delivery`` is what makes an alert go out once: one row per (event, device),
claimed *before* the message is handed to FCM. ``result`` is ``sending`` (claimed; a crash here
leaves it, and the alert is not sent again), ``sent`` (FCM accepted it), ``failed`` (a temporary
failure; the next run tries again, up to 3 attempts, while the alert still matters),
``unregistered`` (FCM said the token is gone and it was deleted), ``invalid`` (FCM refused the
message), ``expired`` (not sent: it no longer mattered). It is deleted with its event, which is
deleted with the flight's ``app.flight_status`` row.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
CREATE TABLE app.device_push_token (
    device_id  uuid PRIMARY KEY REFERENCES app.installation (id) ON DELETE CASCADE,
    token      text NOT NULL CHECK (length(token) BETWEEN 16 AND 4096),
    platform   text NOT NULL CHECK (platform IN ('android')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX device_push_token_token_idx ON app.device_push_token (token);
COMMENT ON TABLE app.device_push_token IS
    'FCM registration token of a phone with "Flight alerts on this phone" on (ADR 037). Never logged.';

CREATE TABLE app.flight_alert_delivery (
    event_id   bigint NOT NULL REFERENCES app.flight_event (id) ON DELETE CASCADE,
    device_id  uuid NOT NULL REFERENCES app.installation (id) ON DELETE CASCADE,
    result     text NOT NULL CHECK (result IN ('sending', 'sent', 'failed', 'unregistered',
                                               'invalid', 'expired')),
    attempts   smallint NOT NULL DEFAULT 1 CHECK (attempts BETWEEN 1 AND 10),
    claimed_at timestamptz NOT NULL DEFAULT now(),
    sent_at    timestamptz,
    PRIMARY KEY (event_id, device_id),
    CHECK ((result = 'sent') = (sent_at IS NOT NULL))
);
CREATE INDEX flight_alert_delivery_device_idx ON app.flight_alert_delivery (device_id);
COMMENT ON TABLE app.flight_alert_delivery IS
    'One row per alert event and phone, claimed before sending so an alert goes out once (ADR 037).';
"""
    )


def downgrade() -> None:
    op.execute(
        """
DROP TABLE app.flight_alert_delivery;
DROP TABLE app.device_push_token;
"""
    )
