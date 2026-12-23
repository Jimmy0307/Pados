"""Append-only identity audit events.

Revision ID: 20261223_0023
Revises: 20261223_0022
Create Date: 2026-12-23

Pairing, sessions, device revocation, single sign-on, step-up and enrollment (``pados.identity.audit``). The
application gives each event its id before it is stored, so delivering an event twice stores it once. Rows can be
added only: UPDATE, DELETE and TRUNCATE are refused. No token, code, address or session id is stored; ``session_ref``
is a short prefix of a hash that cannot be turned back into a session.

Downgrade drops the table and with it the recorded events: take a backup first. Nothing else depends on it.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "20261223_0023"
down_revision: str | None = "20261223_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE identity_audit_events (
          event_id uuid PRIMARY KEY,
          seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
          occurred_at timestamptz NOT NULL,
          recorded_at timestamptz NOT NULL DEFAULT now(),
          event_type text NOT NULL CHECK (event_type ~ '^[A-Z][A-Z_]{2,47}$'),
          outcome text NOT NULL CHECK (outcome IN ('SUCCEEDED', 'REFUSED', 'FAILED')),
          reason text NULL CHECK (reason ~ '^[A-Z][A-Z0-9_]{1,95}$'),
          subject_kind text NULL CHECK (subject_kind IN ('DEVICE', 'ACTOR')),
          subject_id text NULL CHECK (length(subject_id) BETWEEN 1 AND 128),
          provider_id text NULL CHECK (length(provider_id) BETWEEN 1 AND 128),
          session_ref text NULL CHECK (session_ref ~ '^[0-9a-f]{12}$'),
          surface text NOT NULL CHECK (surface IN ('LOCAL', 'REMOTE')),
          occurrences integer NOT NULL DEFAULT 1 CHECK (occurrences >= 1),
          CONSTRAINT ck_identity_audit_events_subject CHECK ((subject_kind IS NULL) = (subject_id IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_identity_audit_events_type_seq ON identity_audit_events (event_type, seq DESC)")
    op.execute(
        """
        CREATE FUNCTION identity_audit_events_append_only() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION 'IDENTITY_AUDIT_APPEND_ONLY: % is refused', TG_OP;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_identity_audit_events_append_only
        BEFORE UPDATE OR DELETE ON identity_audit_events
        FOR EACH ROW EXECUTE FUNCTION identity_audit_events_append_only()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_identity_audit_events_no_truncate
        BEFORE TRUNCATE ON identity_audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION identity_audit_events_append_only()
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS identity_audit_events")
    op.execute("DROP FUNCTION IF EXISTS identity_audit_events_append_only()")
