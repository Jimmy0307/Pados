"""Planning data beside the task drafts: dates, priority, milestones, owner label and links between goals.

Revision ID: 20261224_0025_planning
Revises: 20261223_0024
Create Date: 2026-12-24

The id carries a name, so that another change made from the same parent can be put before or after it by editing only
``down_revision``. Nothing here is execution state: a date or a priority never makes a task ready, running or done.

``project_task_drafts`` gets five columns, each with a default, so existing rows and older writers stay valid.
``project_goal_id``, ``from_goal_id`` and ``to_goal_id`` name the FIRST version of a goal, like the task drafts do.
A link names a goal, or one task of it; the composite foreign keys make a task of another goal impossible.

The downgrade drops the planning data only. Goals, tasks and their dependencies stay as they are.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "20261224_0025_planning"
down_revision: str | None = "20261223_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("start_date", "due_date", "priority", "milestone_id", "owner_label")


def _create_dates() -> None:
    op.execute(
        """
        CREATE TABLE project_milestones (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            title text NOT NULL,
            due_date date NULL,
            revision integer NOT NULL DEFAULT 1,
            archived_at timestamptz NULL,
            idempotency_key text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (project_id, id),
            UNIQUE (project_id, idempotency_key),
            CHECK (revision > 0),
            CHECK (char_length(title) BETWEEN 1 AND 200)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE project_goal_schedules (
            project_goal_id uuid PRIMARY KEY REFERENCES project_goals(id) ON DELETE CASCADE,
            start_date date NULL,
            due_date date NULL,
            revision integer NOT NULL DEFAULT 1,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK (revision > 0),
            CHECK (start_date IS NULL OR due_date IS NULL OR start_date <= due_date)
        )
        """
    )
    op.execute(
        """
        ALTER TABLE project_task_drafts
            ADD COLUMN start_date date NULL,
            ADD COLUMN due_date date NULL,
            ADD COLUMN priority text NOT NULL DEFAULT 'NORMAL',
            ADD COLUMN milestone_id uuid NULL,
            ADD COLUMN owner_label text NOT NULL DEFAULT '',
            ADD CONSTRAINT ck_project_task_drafts_dates
                CHECK (start_date IS NULL OR due_date IS NULL OR start_date <= due_date),
            ADD CONSTRAINT ck_project_task_drafts_priority CHECK (priority IN ('LOW', 'NORMAL', 'HIGH', 'URGENT')),
            ADD CONSTRAINT ck_project_task_drafts_owner CHECK (char_length(owner_label) <= 100),
            ADD CONSTRAINT fk_project_task_drafts_milestone
                FOREIGN KEY (project_id, milestone_id) REFERENCES project_milestones(project_id, id)
        """
    )


def _create_links() -> None:
    op.execute(
        """
        CREATE TABLE project_item_links (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            relation text NOT NULL,
            from_project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            from_goal_id uuid NOT NULL REFERENCES project_goals(id) ON DELETE CASCADE,
            from_task_id uuid NULL,
            to_project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            to_goal_id uuid NOT NULL REFERENCES project_goals(id) ON DELETE CASCADE,
            to_task_id uuid NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (from_goal_id, from_task_id)
                REFERENCES project_task_drafts(project_goal_id, id) ON DELETE CASCADE,
            FOREIGN KEY (to_goal_id, to_task_id)
                REFERENCES project_task_drafts(project_goal_id, id) ON DELETE CASCADE,
            CHECK (relation IN ('DEPENDS_ON', 'RELATED_TO')),
            CHECK (from_goal_id <> to_goal_id)
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX ux_project_item_links_ends ON project_item_links(
            relation, from_goal_id, COALESCE(from_task_id, from_goal_id), to_goal_id, COALESCE(to_task_id, to_goal_id))
        """
    )
    op.execute("CREATE INDEX ix_project_item_links_to ON project_item_links(to_goal_id)")


def upgrade() -> None:
    _create_dates()
    _create_links()


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS project_item_links")
    op.execute(
        """
        ALTER TABLE project_task_drafts
            DROP CONSTRAINT IF EXISTS fk_project_task_drafts_milestone,
            DROP CONSTRAINT IF EXISTS ck_project_task_drafts_owner,
            DROP CONSTRAINT IF EXISTS ck_project_task_drafts_priority,
            DROP CONSTRAINT IF EXISTS ck_project_task_drafts_dates,
            DROP COLUMN IF EXISTS owner_label,
            DROP COLUMN IF EXISTS milestone_id,
            DROP COLUMN IF EXISTS priority,
            DROP COLUMN IF EXISTS due_date,
            DROP COLUMN IF EXISTS start_date
        """
    )
    op.execute("DROP TABLE IF EXISTS project_goal_schedules")
    op.execute("DROP TABLE IF EXISTS project_milestones")
