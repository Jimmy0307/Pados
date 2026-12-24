"""Scheduled work: a frozen request with a time rule or a document trigger, and what each firing led to.

Revision ID: 20261224_0027_schedules
Revises: 20261224_0026
Create Date: 2026-12-24

The id carries a name, so that another change made from the same parent can be put before or after it by editing only
``down_revision``.

A schedule authorizes nothing. When it fires, ``pados.schedules`` creates an ordinary work request and asks for its
ordinary approval; ``work_schedule_runs`` remembers that request and how it ended. Two constraints hold also between
two server processes: a moment (or a document version) of a schedule has one row, and a schedule has at most one
request that waits for an answer.

Additive: two new tables. The downgrade drops them; the requests, approvals and runs they led to stay.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "20261224_0027_schedules"
down_revision: str | None = "20261224_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _create_schedules() -> None:
    op.execute(
        """
        CREATE TABLE work_schedules (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            title text NOT NULL,
            body text NOT NULL,
            work_kind text NOT NULL,
            work_inputs jsonb NOT NULL,
            inputs_digest text NOT NULL,
            trigger_kind text NOT NULL,
            time_rule jsonb NULL,
            document_id uuid NULL,
            document_title text NULL,
            document_seen integer NULL,
            late_policy text NOT NULL DEFAULT 'RUN_ONCE',
            wait_hours integer NOT NULL DEFAULT 24,
            ends_on date NULL,
            max_requests integer NULL,
            asked integer NOT NULL DEFAULT 0,
            next_run_at timestamptz NULL,
            status text NOT NULL DEFAULT 'ACTIVE',
            status_code text NULL,
            revision integer NOT NULL DEFAULT 1,
            content_hash text NOT NULL,
            idempotency_key text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (project_id, idempotency_key),
            CHECK (char_length(title) BETWEEN 1 AND 300),
            CHECK (jsonb_typeof(work_inputs) = 'object'),
            CHECK (trigger_kind IN ('TIME', 'DOCUMENT')),
            CHECK ((trigger_kind = 'TIME') = (time_rule IS NOT NULL)),
            CHECK ((trigger_kind = 'DOCUMENT') = (document_id IS NOT NULL AND document_seen IS NOT NULL)),
            CHECK (late_policy IN ('RUN_ONCE', 'SKIP')),
            CHECK (wait_hours BETWEEN 1 AND 720),
            CHECK (max_requests IS NULL OR max_requests > 0),
            CHECK (asked >= 0 AND revision > 0),
            CHECK (status IN ('ACTIVE', 'PAUSED', 'ENDED', 'DELETED')),
            CHECK (trigger_kind = 'DOCUMENT' OR status <> 'ACTIVE' OR next_run_at IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX ix_work_schedules_due ON work_schedules(next_run_at) WHERE status = 'ACTIVE'")


def _create_runs() -> None:
    op.execute(
        """
        CREATE TABLE work_schedule_runs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            schedule_id uuid NOT NULL REFERENCES work_schedules(id) ON DELETE CASCADE,
            due_at timestamptz NOT NULL,
            document_version integer NULL,
            state text NOT NULL,
            code text NULL,
            missed integer NOT NULL DEFAULT 0,
            request_id uuid NULL REFERENCES control_work_requests(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            settled_at timestamptz NULL,
            CHECK (missed >= 0),
            CHECK (state IN ('ASKED', 'STARTED', 'EXPIRED', 'REFUSED', 'REPLACED', 'SKIPPED_WAITING', 'MISSED',
                             'FAILED', 'WITHDRAWN'))
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX ux_work_schedule_runs_moment ON work_schedule_runs(schedule_id, due_at) "
               "WHERE document_version IS NULL")
    op.execute("CREATE UNIQUE INDEX ux_work_schedule_runs_version ON work_schedule_runs(schedule_id, document_version) "
               "WHERE document_version IS NOT NULL")
    op.execute("CREATE UNIQUE INDEX ux_work_schedule_runs_open ON work_schedule_runs(schedule_id) "
               "WHERE state = 'ASKED'")
    op.execute("CREATE INDEX ix_work_schedule_runs_request ON work_schedule_runs(request_id)")


def upgrade() -> None:
    _create_schedules()
    _create_runs()


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS work_schedule_runs")
    op.execute("DROP TABLE IF EXISTS work_schedules")
