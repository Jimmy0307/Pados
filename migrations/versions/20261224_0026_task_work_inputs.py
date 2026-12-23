"""The typed inputs of a planned task (project_task_drafts.work_inputs).

Revision ID: 20261224_0026
Revises: 20261224_0025_planning
Create Date: 2026-12-24

A kind of work may ask for typed inputs (``pados.work_kinds``): exact document versions, a choice, a table. A task keeps
what its person chose until a plan copies it into the immutable request. It authorizes nothing.

Additive: one column with a default, so an older program keeps working. The downgrade drops the column; the plans made
before it keep their own copy.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "20261224_0026"
down_revision: str | None = "20261224_0025_planning"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE project_task_drafts ADD COLUMN work_inputs jsonb NOT NULL DEFAULT '{}'::jsonb "
               "CONSTRAINT ck_project_task_drafts_work_inputs CHECK (jsonb_typeof(work_inputs) = 'object')")


def downgrade() -> None:
    op.execute("ALTER TABLE project_task_drafts DROP COLUMN IF EXISTS work_inputs")
