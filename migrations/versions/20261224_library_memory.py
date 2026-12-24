"""Vectors of memory texts, for the search by meaning on the Memory page (operational lineage).

Revision ID: 20261224_library_memory

A cache next to ``memory_records``: one vector for each memory and model, with the hash of the text it was made from.
Nothing in the memory authority refers to it, and it can be computed again at any time. Downgrade drops it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261224_library_memory"
down_revision: str | None = "20261224_0027_schedules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE memory_text_embeddings (
          memory_id uuid NOT NULL REFERENCES memory_records(id) ON DELETE CASCADE,
          model text NOT NULL,
          text_hash char(64) NOT NULL,
          embedding vector NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (memory_id, model)
        )""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS memory_text_embeddings")
