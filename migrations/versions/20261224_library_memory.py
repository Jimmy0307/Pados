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
    op.execute("""
        CREATE FUNCTION forget_memory_text_embeddings() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          DELETE FROM memory_text_embeddings WHERE memory_id = OLD.id;
          RETURN NULL;
        END $$""")
    op.execute("""
        CREATE TRIGGER memory_text_changed AFTER UPDATE ON memory_records FOR EACH ROW
        WHEN (OLD.title IS DISTINCT FROM NEW.title OR OLD.content_summary IS DISTINCT FROM NEW.content_summary)
        EXECUTE FUNCTION forget_memory_text_embeddings()""")
    # The older column holds three bytes of the SHA-256 of title and text. Nothing reads it, and it may be empty.
    op.execute("""
        CREATE FUNCTION forget_memory_text_hash() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          NEW.embedding := NULL;
          RETURN NEW;
        END $$""")
    op.execute("""
        CREATE TRIGGER memory_text_hash_changed BEFORE UPDATE ON memory_records FOR EACH ROW
        WHEN (OLD.title IS DISTINCT FROM NEW.title OR OLD.content_summary IS DISTINCT FROM NEW.content_summary)
        EXECUTE FUNCTION forget_memory_text_hash()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS memory_text_hash_changed ON memory_records")
    op.execute("DROP FUNCTION IF EXISTS forget_memory_text_hash()")
    op.execute("DROP TRIGGER IF EXISTS memory_text_changed ON memory_records")
    op.execute("DROP FUNCTION IF EXISTS forget_memory_text_embeddings()")
    op.execute("DROP TABLE IF EXISTS memory_text_embeddings")
