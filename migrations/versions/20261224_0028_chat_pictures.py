"""Pictures of a conversation: attached by a person, or made by a model (chat_pictures).

Revision ID: 20261224_0028_pictures
Revises: 20261224_0027_schedules
Create Date: 2026-12-24

The picture is kept in the database and not in a folder, so that deleting a conversation or a project removes it and a
backup holds it together with the answers about it. Its size is bounded here as well as in ``pados.pictures``.

Additive: one new table. The downgrade drops it with the pictures in it; the questions and answers stay.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "20261224_0028_pictures"
down_revision: str | None = "20261224_0027_schedules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE chat_pictures (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          conversation_id uuid NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
          name varchar(200) NOT NULL,
          origin varchar(12) NOT NULL CHECK (origin IN ('UPLOAD', 'PROJECT_FILE', 'MODEL')),
          made_by jsonb,
          media_type varchar(20) NOT NULL CHECK (media_type IN ('image/png', 'image/jpeg')),
          width integer NOT NULL CHECK (width >= 1),
          height integer NOT NULL CHECK (height >= 1),
          size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 8388608),
          sha256 char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
          source_sha256 char(64) NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
          data bytea NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_chat_pictures_made_by CHECK ((origin = 'MODEL') = (made_by IS NOT NULL)),
          CONSTRAINT ck_chat_pictures_size CHECK (octet_length(data) = size_bytes),
          CONSTRAINT uq_chat_pictures_content UNIQUE (conversation_id, sha256, source_sha256)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS chat_pictures")
