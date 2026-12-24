"""Keeping a folder of documents for years: folder files, review dates and, by choice, the original files (corpus lineage).

* ``corpus_project_files`` remembers which file of which chosen folder became which document, so that choosing the folder
  again adds a new version to the right document. The import jobs carry the same two names.
* ``corpus_project_documents.review_on`` is an optional date on which a person wants to look at a document again.
* ``corpus_originals`` holds the bytes of imported files, once for each content, only for projects whose setting
  ``keep_originals`` a person turned on. ``corpus_project_originals`` is a project's reference to them; the bytes go with
  the last reference. They lie in this database, so that they are stored, removed, backed up and restored together with
  the text they belong to.

Additive: no existing row changes, and originals are off for every project.

Downgrade: refused (``KNOWLEDGE_DOWNGRADE_REFUSED``) while one of these tables or dates holds something, because the older
schema has no place for it. Recovery is then the backup from before the upgrade.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261224_library_corpus"
down_revision: str | None = "20261223_0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE = """
ALTER TABLE corpus_project_documents ADD COLUMN review_on date;
CREATE INDEX ix_corpus_project_documents_review ON corpus_project_documents(project_id, review_on)
    WHERE review_on IS NOT NULL;
ALTER TABLE corpus_knowledge_jobs ADD COLUMN source_folder text, ADD COLUMN source_path text;

CREATE TABLE corpus_project_files (
    project_id uuid NOT NULL,
    folder text NOT NULL,
    path text NOT NULL,
    project_document_id uuid NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, folder, path),
    FOREIGN KEY (project_document_id, project_id)
        REFERENCES corpus_project_documents(id, project_id) ON DELETE CASCADE
);
CREATE INDEX ix_corpus_project_files_document ON corpus_project_files(project_document_id);

CREATE TABLE corpus_project_knowledge_settings (
    project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    keep_originals boolean NOT NULL DEFAULT false,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE corpus_originals (
    content_hash text PRIMARY KEY CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    size_bytes bigint NOT NULL,
    content bytea NOT NULL CHECK (octet_length(content) = size_bytes)
);
ALTER TABLE corpus_originals ALTER COLUMN content SET STORAGE EXTERNAL;

CREATE TABLE corpus_project_originals (
    version_id uuid PRIMARY KEY REFERENCES corpus_project_document_versions(id) ON DELETE CASCADE,
    project_id uuid NOT NULL,
    content_hash text NOT NULL REFERENCES corpus_originals(content_hash) ON DELETE RESTRICT,
    kept_by text NOT NULL,
    kept_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_corpus_project_originals_content ON corpus_project_originals(content_hash);
CREATE INDEX ix_corpus_project_originals_project ON corpus_project_originals(project_id);
"""

DOWNGRADE_GUARD = """
DO $body$
BEGIN
    IF EXISTS (SELECT 1 FROM corpus_project_files) OR EXISTS (SELECT 1 FROM corpus_originals)
       OR EXISTS (SELECT 1 FROM corpus_project_knowledge_settings WHERE keep_originals)
       OR EXISTS (SELECT 1 FROM corpus_project_documents WHERE review_on IS NOT NULL)
    THEN
        RAISE EXCEPTION 'KNOWLEDGE_DOWNGRADE_REFUSED: folder files, review dates or original files exist that the older '
            'schema cannot hold; restore the backup taken before the upgrade instead';
    END IF;
END $body$;
"""

DOWNGRADE = """
DROP TABLE corpus_project_originals;
DROP TABLE corpus_originals;
DROP TABLE corpus_project_knowledge_settings;
DROP TABLE corpus_project_files;
ALTER TABLE corpus_knowledge_jobs DROP COLUMN source_path, DROP COLUMN source_folder;
DROP INDEX ix_corpus_project_documents_review;
ALTER TABLE corpus_project_documents DROP COLUMN review_on;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE_GUARD)
    op.execute(DOWNGRADE)
