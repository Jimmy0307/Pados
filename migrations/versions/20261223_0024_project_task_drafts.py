"""Tasks a person writes and edits before any plan exists (project_task_drafts).

Revision ID: 20261223_0024
Revises: 20261223_0023
Create Date: 2026-12-23

``project_tasks`` (P6.11) cannot hold these rows: it needs an approved ``project_plans`` row, its content is hashed
once, and it has no parent, order, revision or archive mark. A person writes tasks first and plans them later, so the
editable text lives here, attached to the project goal. These rows authorize nothing and record no execution: a plan
copies them into an immutable ``project_plans`` snapshot, and execution state is always read from the TaskLoop.

``project_goal_id`` names the FIRST version of the goal, so the tasks stay in place when the goal gets a new version.
The composite foreign keys make a parent or a dependency in another goal (and so in another project) impossible.

Additive: no existing table changes. The downgrade drops the two tables; the plans made from them keep their snapshot,
and the edit history stays in ``project_goal_events``.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "20261223_0024"
down_revision: str | None = "20261223_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE project_task_drafts (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            project_goal_id uuid NOT NULL REFERENCES project_goals(id) ON DELETE CASCADE,
            parent_id uuid NULL,
            title text NOT NULL,
            description text NOT NULL DEFAULT '',
            acceptance_criteria jsonb NOT NULL DEFAULT '[]'::jsonb,
            work_kind text NULL,
            position integer NOT NULL,
            revision integer NOT NULL DEFAULT 1,
            reported_done_at timestamptz NULL,
            archived_at timestamptz NULL,
            content_hash text NOT NULL,
            idempotency_key text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (project_goal_id, id),
            UNIQUE (project_goal_id, idempotency_key),
            FOREIGN KEY (project_goal_id, parent_id) REFERENCES project_task_drafts(project_goal_id, id),
            CHECK (parent_id IS NULL OR parent_id <> id),
            CHECK (position >= 0),
            CHECK (revision > 0),
            CHECK (char_length(title) BETWEEN 1 AND 200)
        )
        """
    )
    op.execute("CREATE INDEX ix_project_task_drafts_tree ON project_task_drafts(project_goal_id, parent_id, position)")
    op.execute(
        """
        CREATE TABLE project_task_draft_dependencies (
            project_goal_id uuid NOT NULL REFERENCES project_goals(id) ON DELETE CASCADE,
            task_id uuid NOT NULL,
            depends_on_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (task_id, depends_on_id),
            FOREIGN KEY (project_goal_id, task_id)
                REFERENCES project_task_drafts(project_goal_id, id) ON DELETE CASCADE,
            FOREIGN KEY (project_goal_id, depends_on_id)
                REFERENCES project_task_drafts(project_goal_id, id) ON DELETE CASCADE,
            CHECK (task_id <> depends_on_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_project_task_draft_dependencies_goal ON project_task_draft_dependencies(project_goal_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS project_task_draft_dependencies")
    op.execute("DROP TABLE IF EXISTS project_task_drafts")
