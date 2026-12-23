"""Project-scoped knowledge: one canonical document, one association per project (corpus lineage).

Until now ``corpus_documents.project_id`` made a document the property of one project. This revision moves the project
side into ``corpus_project_documents`` (title, tags, notes, classification, status, who and when) and records which
versions a project itself imported in ``corpus_project_document_versions``: a version another project added to the same
canonical document must stay invisible. It is additive: no existing row is changed or dropped, ``project_id`` is kept
as provenance, and every document that has a project gets its association and memberships here.

Downgrade: the old schema can hold one project per document and no project metadata. The downgrade therefore refuses
(``KNOWLEDGE_DOWNGRADE_REFUSED``) as soon as anything exists that it would lose. Recovery is then to restore the backup
taken before the upgrade (docs/product/KNOWLEDGE_BASE.md, "Going back").
"""

from collections.abc import Sequence

from alembic import op


revision: str = "20261223_0021"
down_revision: str | None = "20260730_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CLASSIFICATIONS = "('PUBLIC', 'INTERNAL', 'CONFIDENTIAL', 'RESTRICTED')"

TABLES = f"""
CREATE TABLE corpus_project_documents (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    document_id uuid NOT NULL REFERENCES corpus_documents(id) ON DELETE RESTRICT,
    title text NOT NULL,
    title_override text,
    tags jsonb NOT NULL DEFAULT '[]'::jsonb,
    notes text NOT NULL DEFAULT '',
    classification text NOT NULL CHECK (classification IN {CLASSIFICATIONS}),
    status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'ARCHIVED')),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, document_id),
    UNIQUE (id, project_id)
);
CREATE INDEX ix_corpus_project_documents_document ON corpus_project_documents(document_id);
CREATE INDEX ix_corpus_project_documents_recent ON corpus_project_documents(project_id, updated_at DESC);

CREATE TABLE corpus_project_document_versions (
    id uuid PRIMARY KEY,
    project_document_id uuid NOT NULL,
    project_id uuid NOT NULL,
    document_version_id uuid NOT NULL REFERENCES corpus_document_versions(id) ON DELETE RESTRICT,
    ordinal integer NOT NULL CHECK (ordinal > 0),
    file_name text NOT NULL,
    malware_scan text NOT NULL DEFAULT 'NOT_CONFIGURED' CHECK (malware_scan IN ('CLEAN', 'NOT_CONFIGURED')),
    parser_version text NOT NULL,
    warnings jsonb NOT NULL DEFAULT '[]'::jsonb,
    embedded_model text,
    embedded_chunks integer NOT NULL DEFAULT 0,
    imported_by text NOT NULL,
    imported_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (project_document_id, project_id)
        REFERENCES corpus_project_documents(id, project_id) ON DELETE CASCADE,
    UNIQUE (project_id, document_version_id),
    UNIQUE (project_document_id, ordinal)
);
CREATE INDEX ix_corpus_project_versions_version ON corpus_project_document_versions(document_version_id);

CREATE TABLE corpus_project_relationships (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    left_document_id uuid NOT NULL,
    right_document_id uuid NOT NULL,
    relationship_type text NOT NULL,
    status text NOT NULL CHECK (status IN ('PROPOSED', 'CONFIRMED', 'REJECTED')),
    origin text NOT NULL CHECK (origin IN ('PERSON', 'DETERMINISTIC', 'LEGACY')),
    signal text,
    evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
    note text NOT NULL DEFAULT '',
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    decided_by text,
    decided_at timestamptz,
    CHECK (left_document_id <> right_document_id),
    CHECK (status = 'PROPOSED' OR decided_by IS NOT NULL),
    FOREIGN KEY (left_document_id, project_id)
        REFERENCES corpus_project_documents(id, project_id) ON DELETE CASCADE,
    FOREIGN KEY (right_document_id, project_id)
        REFERENCES corpus_project_documents(id, project_id) ON DELETE CASCADE,
    UNIQUE (project_id, left_document_id, right_document_id, relationship_type)
);
CREATE INDEX ix_corpus_project_relationships_right ON corpus_project_relationships(right_document_id);

CREATE TABLE corpus_knowledge_jobs (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    kind text NOT NULL CHECK (kind IN ('IMPORT', 'REINDEX')),
    status text NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED')),
    stage text NOT NULL,
    progress_done integer NOT NULL DEFAULT 0,
    progress_total integer NOT NULL DEFAULT 0,
    file_name text,
    file_size bigint,
    content_hash text,
    title text,
    classification text CHECK (classification IN {CLASSIFICATIONS}),
    target_document_id uuid REFERENCES corpus_project_documents(id) ON DELETE CASCADE,
    result_document_id uuid REFERENCES corpus_project_documents(id) ON DELETE CASCADE,
    outcome text,
    warnings jsonb NOT NULL DEFAULT '[]'::jsonb,
    error_code text,
    retryable boolean NOT NULL DEFAULT false,
    attempts integer NOT NULL DEFAULT 0,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    heartbeat_at timestamptz,
    finished_at timestamptz
);
CREATE INDEX ix_corpus_knowledge_jobs_recent ON corpus_knowledge_jobs(project_id, created_at DESC);

CREATE TABLE corpus_purge_tombstones (
    id uuid PRIMARY KEY,
    content_hash text NOT NULL,
    versions integer NOT NULL,
    pages integer NOT NULL,
    chunks integer NOT NULL,
    evidence_spans integer NOT NULL,
    reason text NOT NULL,
    purged_by text NOT NULL,
    purged_at timestamptz NOT NULL DEFAULT now()
);
CREATE FUNCTION corpus_purge_tombstones_append_only() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
    RAISE EXCEPTION 'CORPUS_TOMBSTONE_APPEND_ONLY';
END $body$;
CREATE TRIGGER corpus_purge_tombstones_append_only BEFORE UPDATE OR DELETE ON corpus_purge_tombstones
    FOR EACH ROW EXECUTE FUNCTION corpus_purge_tombstones_append_only();

CREATE TABLE corpus_project_removed_levels (
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    content_hash text NOT NULL,
    classification text NOT NULL CHECK (classification IN {CLASSIFICATIONS}),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, content_hash)
);

ALTER TABLE corpus_pages ADD COLUMN anchor jsonb;
ALTER TABLE corpus_document_versions ADD COLUMN detected_doi text;

CREATE TABLE corpus_chunk_embeddings (
    chunk_id uuid NOT NULL REFERENCES corpus_chunks(id) ON DELETE CASCADE,
    model text NOT NULL,
    embedding vector NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chunk_id, model)
);
"""

BACKFILL = """
INSERT INTO corpus_project_documents
    (id, project_id, document_id, title, classification, created_by, created_at, updated_by, updated_at)
SELECT gen_random_uuid(), d.project_id, d.id, d.canonical_title,
       CASE WHEN upper(p.classification) IN ('PUBLIC', 'INTERNAL', 'CONFIDENTIAL', 'RESTRICTED')
            THEN upper(p.classification) ELSE 'RESTRICTED' END,
       'migration:20261223_0021', d.created_at, 'migration:20261223_0021', d.updated_at
FROM corpus_documents d JOIN projects p ON p.id = d.project_id;

INSERT INTO corpus_project_document_versions
    (id, project_document_id, project_id, document_version_id, ordinal, file_name, parser_version, warnings,
     imported_by, imported_at)
SELECT gen_random_uuid(), a.id, a.project_id, v.id,
       row_number() OVER (PARTITION BY v.document_id ORDER BY v.created_at, v.id),
       v.source_path, v.parser_version, v.warnings, 'migration:20261223_0021', v.created_at
FROM corpus_document_versions v JOIN corpus_project_documents a ON a.document_id = v.document_id;

INSERT INTO corpus_project_relationships
    (id, project_id, left_document_id, right_document_id, relationship_type, status, origin, created_by, created_at)
SELECT gen_random_uuid(), l.project_id, l.id, r.id, x.relationship_type, 'PROPOSED', 'LEGACY',
       'migration:20261223_0021', x.created_at
FROM corpus_document_relationships x
JOIN corpus_project_documents l ON l.document_id = x.left_document_id
JOIN corpus_project_documents r ON r.document_id = x.right_document_id AND r.project_id = l.project_id
WHERE l.id <> r.id;
"""

# Everything the 0011 schema cannot represent. ``project_id`` is still on corpus_documents, so an untouched backfill
# loses nothing; any later change does.
DOWNGRADE_GUARD = """
DO $body$
BEGIN
    IF EXISTS (SELECT 1 FROM corpus_project_documents a JOIN corpus_documents d ON d.id = a.document_id
               WHERE a.created_by <> 'migration:20261223_0021' OR a.updated_by <> 'migration:20261223_0021'
                  OR d.project_id IS DISTINCT FROM a.project_id)
       OR EXISTS (SELECT 1 FROM corpus_documents d WHERE d.project_id IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM corpus_project_documents a WHERE a.document_id = d.id))
       OR EXISTS (SELECT 1 FROM corpus_project_document_versions WHERE imported_by <> 'migration:20261223_0021')
       OR EXISTS (SELECT 1 FROM corpus_project_relationships WHERE origin <> 'LEGACY' OR status <> 'PROPOSED')
       OR EXISTS (SELECT 1 FROM corpus_knowledge_jobs WHERE status IN ('QUEUED', 'RUNNING'))
       OR EXISTS (SELECT 1 FROM corpus_purge_tombstones)
       OR EXISTS (SELECT 1 FROM corpus_project_removed_levels)
       OR EXISTS (SELECT 1 FROM corpus_pages WHERE anchor IS NOT NULL)
    THEN
        RAISE EXCEPTION 'KNOWLEDGE_DOWNGRADE_REFUSED: project knowledge exists that the older schema cannot hold; '
            'restore the backup taken before the upgrade instead';
    END IF;
END $body$;
"""


def upgrade() -> None:
    op.execute(TABLES)
    op.execute(BACKFILL)


def downgrade() -> None:
    op.execute(DOWNGRADE_GUARD)
    op.execute(
        """
        DROP TABLE corpus_chunk_embeddings;
        ALTER TABLE corpus_document_versions DROP COLUMN detected_doi;
        ALTER TABLE corpus_pages DROP COLUMN anchor;
        DROP TABLE corpus_project_removed_levels;
        DROP TABLE corpus_purge_tombstones;
        DROP FUNCTION corpus_purge_tombstones_append_only();
        DROP TABLE corpus_knowledge_jobs;
        DROP TABLE corpus_project_relationships;
        DROP TABLE corpus_project_document_versions;
        DROP TABLE corpus_project_documents;
        """
    )
