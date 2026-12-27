# SPDX-License-Identifier: AGPL-3.0-only
"""The project knowledge service: what the control routes call.

Each call states the asking project. The service checks that the operational project exists, opens the corpus
database, and hands the project id to the query modules; none of them has an unscoped entry point.
"""
from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import AsyncIterator, Callable, Collection, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from pados.config import Settings
from pados.corpus.associations import Provenance
from pados.corpus.operator_config import corpus_settings
from pados.db.engine import bind_parent_deadline
from pados.enterprise.classification import DataClassification
from pados.logging_config import get_logger
from pados.project_knowledge import (
    documents,
    exact,
    folders,
    indexing,
    jobs,
    originals,
    relationships,
    removal,
    staging,
)
from pados.project_knowledge.availability import (
    OperationalProjects,
    ProjectAuthority,
    availability,
    configuration,
    staging_root,
)
from pados.project_knowledge.background import Heartbeat, WorkerPool
from pados.project_knowledge.errors import AUTOMATIC_RETRY, KnowledgeError
from pados.project_knowledge.extraction import extract
from pados.project_knowledge.formats import FORMATS, format_of, safe_file_name
from pados.project_knowledge.publishing import FolderPlace, NewContent, publish, read_again
from pados.project_knowledge.jobs import NewJob
from pados.project_knowledge.library import Library
from pados.project_knowledge.relationships import NewRelationship
from pados.project_knowledge.search import search
from pados.project_knowledge.tools import TEXT_REFUSED, OcrSettings
from pados.project_knowledge.upload_marks import clean_up, marked

_LOG = get_logger("pados.project_knowledge")
MAX_ATTEMPTS = 3
RETRY_SECONDS = (1.0, 3.0)
WORKERS = 2
HEARTBEAT_SECONDS = 30.0  # well below ``jobs.STALE_SECONDS``


@dataclass(frozen=True)
class ImportRequest:
    file_name: str
    actor: str
    title: str | None = None
    classification: DataClassification | None = None
    target: str | None = None
    folder: str | None = None  # a file of a chosen folder: its document is looked up here, not taken from the caller
    path: str | None = None
    sha256: str | None = None  # of the file that was looked at before; other bytes are refused


def _effective(item: dict[str, Any], project: DataClassification) -> dict[str, Any]:
    """A document is never less strict than its project, also when the project's level was raised afterwards."""
    own = DataClassification(item["classification"])
    return {**item, "classification": (project if project.rank > own.rank else own).value}


class KnowledgeService:
    def __init__(self, settings: Settings, *, projects: ProjectAuthority | None = None, engine: Engine | None = None,
                 embedder: indexing.Embedder | None = None, staging_folder: Path | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._settings, self._sleep = settings, sleep
        self._projects = projects or OperationalProjects(settings)
        self._engine, self._embedder = engine, embedder
        self._staging_folder = staging_folder
        self._lock = threading.Lock()
        self._active: set[UUID] = set()
        self._pool: WorkerPool | None = None
        self._heartbeat = Heartbeat(self._beat, "pados-knowledge-heartbeat")
        self.library = Library(self._session, self._project, self._projects)

    # -- plumbing ---------------------------------------------------------------------------------------------------
    @property
    def embedder(self) -> indexing.Embedder:
        with self._lock:
            if self._embedder is None:
                self._embedder = indexing.LocalEmbedder(enabled=self._settings.knowledge_embedding_enabled)
            return self._embedder

    @property
    def staging(self) -> staging.Staging:
        return staging.Staging(self._staging_folder or staging_root(self._settings))

    @property
    def ocr(self) -> OcrSettings:
        value = self._settings
        return OcrSettings(value.knowledge_tesseract_path, value.knowledge_tesseract_version,
                           value.knowledge_tessdata_dir, tuple(value.knowledge_ocr_languages.split("+")),
                           value.knowledge_ocr_max_seconds)

    def _connected(self) -> Engine:
        with self._lock:
            if self._engine is None:
                target = corpus_settings(configuration(self._settings), self._settings)
                self._engine = create_engine(target.database_url, pool_pre_ping=True, pool_size=4, max_overflow=4,
                                             connect_args={"connect_timeout": 3})
            return self._engine

    @contextmanager
    def _session(self) -> Iterator[Session]:
        """One transaction on the corpus database. Driver text never leaves: only a stable code does."""
        try:
            with Session(self._connected(), expire_on_commit=False) as session:
                bind_parent_deadline(session)
                yield session
                session.commit()
        except IntegrityError as exc:
            _LOG.warning("knowledge.conflict", error_type=type(exc.orig).__name__)
            raise KnowledgeError("KNOWLEDGE_CONTENT_CHANGED") from None
        except ProgrammingError as exc:
            if getattr(exc.orig, "sqlstate", None) in {"42P01", "42703"}:  # a table or column of a newer schema
                raise KnowledgeError("KNOWLEDGE_NOT_CONFIGURED") from None
            raise
        except (OperationalError, InterfaceError) as exc:
            _LOG.warning("knowledge.database_unavailable", error_type=type(exc.orig).__name__)
            raise KnowledgeError("KNOWLEDGE_UNAVAILABLE") from None

    @contextmanager
    def _scope(self, project_id: str) -> Iterator[tuple[Session, UUID]]:
        project, _ = self._project(project_id)
        with self._session() as session:
            yield session, project

    def _project(self, project_id: str) -> tuple[UUID, DataClassification]:
        try:
            project = UUID(project_id)
        except ValueError:
            raise KnowledgeError("KNOWLEDGE_PROJECT_NOT_FOUND") from None
        try:
            return project, self._projects.level(project)
        except (OperationalError, InterfaceError):
            raise KnowledgeError("KNOWLEDGE_UNAVAILABLE") from None

    # -- reads --------------------------------------------------------------------------------------------------------
    def find_titles(self, project_ids: list[str], patterns: list[str], limit: int) -> list[dict[str, Any]]:
        """For the search over everything; the caller names the projects, and only those are looked at."""
        with self._session() as session:
            return documents.find_titles(session, [UUID(item) for item in project_ids], patterns, limit)

    def status(self, project_id: str) -> dict[str, Any]:
        project, level = self._project(project_id)
        state = availability(self._settings).view() if self._engine is None or self._staging_folder is None else {
            "state": "READY", "reason": "CURRENT", "next_step": None, "command": None}
        reason, index = self.embedder.unavailable(), None
        if state["state"] == "READY":
            with self._session() as session:
                index = indexing.index_state(session, project, self.embedder.model)
        return {**state, "project_classification": level.value,
                "embedding": {"model": self.embedder.model, "state": "READY" if reason is None else reason,
                              "index": index, "component": indexing.component_view()},
                "ocr": {"engine": "tesseract", "state": self.ocr.state, "live_validation": "NOT_LIVE_VALIDATED"},
                "malware_scanner": staging.scanner_state(self._settings),
                "reranker": {"mode": "SHADOW", "applied": False},
                "formats": [{"label": item.label, "extensions": list(item.extensions), "max_bytes": item.max_bytes,
                             "needs_ocr": item.needs_ocr} for item in FORMATS]}

    def list_documents(self, project_id: str, *, archived: bool, limit: int, offset: int, title: str = "",
                       review_due: bool = False) -> dict[str, Any]:
        project, level = self._project(project_id)
        with self._session() as session:
            found = documents.list_documents(session, project, model=self.embedder.model, limit=limit, offset=offset,
                                             status="ARCHIVED" if archived else "ACTIVE", title=title,
                                             review_due=review_due)
        return {**found, "documents": [_effective(item, level) for item in found["documents"]]}

    def document(self, project_id: str, document_id: str) -> dict[str, Any]:
        project, level = self._project(project_id)
        with self._session() as session:
            return _effective(documents.document(session, project, documents.uuid_or_missing(document_id),
                                                 model=self.embedder.model), level)

    def unit(self, project_id: str, document_id: str, version: int, number: int) -> dict[str, Any]:
        with self._scope(project_id) as (session, project):
            return documents.unit(session, project, documents.uuid_or_missing(document_id), version, number)

    def exact_version(self, project_id: str, document_id: str, version: int) -> dict[str, Any]:
        """One version with all its text (``exact``): the input of work that names this document."""
        project, level = self._project(project_id)
        with self._session() as session:
            return _effective(exact.exact_version(session, project, documents.uuid_or_missing(document_id), version),
                              level)

    def evidence(self, project_id: str, evidence_id: str) -> dict[str, Any]:
        project, level = self._project(project_id)
        with self._session() as session:
            return _effective(documents.evidence(session, project, documents.uuid_or_missing(evidence_id)), level)

    def levels(self, project_id: str, *, document_ids: Collection[str],
               hashes: Collection[str]) -> dict[str, DataClassification]:
        """The level of each document id and content hash this project knows; what is missing is not in its knowledge."""
        project, level = self._project(project_id)
        ids = [documents.uuid_or_missing(item) for item in document_ids]
        found: dict[str, DataClassification] = {}
        with self._session() as session:
            for key, recorded in documents.levels(session, project, identities=ids, hashes=list(hashes)):
                found[key] = max(found.get(key, level), recorded, key=lambda item: item.rank)
        return found

    def search(self, project_id: str, query: str, *, ceiling: DataClassification, limit: int,
               document_ids: Collection[str] | None = None) -> dict[str, Any]:
        project, level = self._project(project_id)
        chosen = None if document_ids is None else [documents.uuid_or_missing(item) for item in document_ids]
        with self._session() as session:
            found = search(session, project, query, ceiling=ceiling, project_level=level, embedder=self.embedder,
                           limit=limit, documents=chosen)
        return {**found, "results": [_effective(item, level) for item in found["results"]]}

    def reading_order(self, project_id: str, document_ids: Collection[str], *, limit: int) -> list[dict[str, Any]]:
        """The passages of some documents in the order of their text; ids that are not this project's give nothing."""
        project, level = self._project(project_id)
        ids = [documents.uuid_or_missing(item) for item in document_ids]
        with self._session() as session:
            return [_effective(item, level) for item in documents.reading_order(session, project, ids, limit=limit)]

    # -- metadata, classification, removal -----------------------------------------------------------------------------
    def update_metadata(self, project_id: str, document_id: str, *, title: str | None, tags: list[str], notes: str,
                        archived: bool, actor: str) -> dict[str, Any]:
        project, level = self._project(project_id)
        with self._session() as session:
            identity = documents.uuid_or_missing(document_id)
            documents.update_metadata(session, project, identity, title=title, tags=tags, notes=notes,
                                      archived=archived, actor=actor)
            return _effective(documents.document(session, project, identity, model=self.embedder.model), level)

    def classify(self, project_id: str, document_id: str, level: DataClassification, *, actor: str,
                 may_lower: bool) -> dict[str, Any]:
        project, floor = self._project(project_id)
        with self._session() as session:
            identity = documents.uuid_or_missing(document_id)
            documents.set_classification(session, project, identity, level, floor=floor, actor=actor,
                                           may_lower=may_lower)
            return _effective(documents.document(session, project, identity, model=self.embedder.model), floor)

    def removal_preview(self, project_id: str, document_id: str) -> dict[str, Any]:
        with self._scope(project_id) as (session, project):
            return removal.preview(session, project, documents.uuid_or_missing(document_id))

    def remove(self, project_id: str, document_id: str, *, confirmation: str, actor: str) -> dict[str, Any]:
        identity = documents.uuid_or_missing(document_id)
        with self._scope(project_id) as (session, project):
            copies = session.execute(text(
                "SELECT id FROM corpus_knowledge_jobs WHERE project_id = :p "
                "AND :d IN (target_document_id, result_document_id)"),
                {"p": project, "d": identity}).scalars().all()
            result = removal.remove(session, project, identity, confirmation=confirmation, actor=actor)
        for job in copies:  # a failed or interrupted import of this document may still have its upload staged
            self.staging.discard(job)
        return result

    # -- relationships -------------------------------------------------------------------------------------------------
    def relationships(self, project_id: str, document_id: str | None) -> list[dict[str, Any]]:
        with self._scope(project_id) as (session, project):
            document = documents.uuid_or_missing(document_id) if document_id else None
            return relationships.list_relationships(session, project, document=document)

    def relate(self, project_id: str, item: NewRelationship, *, actor: str) -> dict[str, Any]:
        with self._scope(project_id) as (session, project):
            return relationships.create(session, project, item, actor=actor)

    def propose_relationships(self, project_id: str, *, actor: str) -> int:
        with self._scope(project_id) as (session, project):
            return relationships.propose(session, project, actor=actor)

    def decide_relationship(self, project_id: str, identity: str, *, confirm: bool, actor: str) -> dict[str, Any]:
        with self._scope(project_id) as (session, project):
            return relationships.decide(session, project, documents.uuid_or_missing(identity), confirm=confirm,
                                        actor=actor)

    def delete_relationship(self, project_id: str, identity: str) -> None:
        with self._scope(project_id) as (session, project):
            relationships.delete(session, project, documents.uuid_or_missing(identity))

    # -- jobs ------------------------------------------------------------------------------------------------------------
    def _owner(self) -> str:
        """Names the database that knows the jobs of the copies here, without saying it in plain words."""
        url = self._connected().url
        return hashlib.sha256(f"{url.host}|{url.port}|{url.database}".encode()).hexdigest()

    def _discard_unrecorded(self, identity: UUID) -> bool:
        with self._session() as session:
            known = jobs.recorded(session, identity)
        return known or self.staging.discard_abandoned(identity)

    def _clean_up(self) -> None:
        """Copies of uploads that no job knows, because PADOS ended in between. The next look tries again what fails."""
        try:
            clean_up(self.staging.root, self._owner(), self._discard_unrecorded)
        except (KnowledgeError, OSError) as exc:
            _LOG.warning("knowledge.uploads_not_cleaned", error_type=type(exc).__name__)

    def jobs(self, project_id: str) -> list[dict[str, Any]]:
        self._clean_up()
        with self._scope(project_id) as (session, project):
            jobs.mark_interrupted(session, project, self._running())
            return jobs.recent(session, project)

    def job(self, project_id: str, job_id: str) -> dict[str, Any]:
        with self._scope(project_id) as (session, project):
            jobs.mark_interrupted(session, project, self._running())
            return jobs.view(jobs.get(session, project, documents.uuid_or_missing(job_id)))

    def _accept(self, project_id: str, request: ImportRequest) -> tuple[UUID, NewJob]:
        """Everything that can be refused before a byte is read."""
        project, floor = self._project(project_id)
        self._clean_up()
        name = safe_file_name(request.file_name)
        format_of(name)
        if request.classification and request.classification.rank < floor.rank:
            raise KnowledgeError("KNOWLEDGE_CLASSIFICATION_BELOW_PROJECT")
        target = documents.uuid_or_missing(request.target) if request.target else None
        folder, path = self._place(request, name)
        if len(request.title or "") > documents.MAX_TITLE or "\0" in (request.title or ""):
            raise KnowledgeError("KNOWLEDGE_REQUEST_INVALID")
        with self._session() as session:
            jobs.assert_capacity(session, project)
            jobs.assert_staging_room(session)
            level = request.classification or floor
            target = folders.target_of(session, project, folder, path) if folder and path else target
            if target:  # a new version keeps the level of its document; only the classification route changes it
                current = DataClassification(documents.association(session, project, target)["classification"])
                if request.classification and request.classification is not current and not folder:
                    raise KnowledgeError("KNOWLEDGE_CLASSIFICATION_CONFLICT")
                level = folders.level_for(floor, current, request.classification) if folder else current
        self._projects.project_into_corpus(project)
        return project, NewJob("IMPORT", request.actor, file_name=name, title=(request.title or "").strip() or None,
                                    classification=level, target=target, folder=folder, path=path)

    @staticmethod
    def _place(request: ImportRequest, name: str) -> tuple[str | None, str | None]:
        if not request.folder and not request.path:
            return None, None
        folder, path = folders.clean_folder(request.folder or ""), folders.clean_path(request.path or "")
        if request.target or path.rsplit("/", 1)[-1] != name:
            raise KnowledgeError("KNOWLEDGE_REQUEST_INVALID")
        return folder, path

    async def start_import(self, project_id: str, request: ImportRequest, stream: AsyncIterator[bytes]) -> dict[str, Any]:
        project, job = await run_in_threadpool(self._accept, project_id, request)
        identity, store = uuid4(), self.staging
        with marked(store.root, identity, self._owner()):
            staged = await store.receive(identity, format_of(str(job.file_name)), stream)
            try:
                if request.sha256 and staged.content_hash != request.sha256:
                    raise KnowledgeError("KNOWLEDGE_FILE_CHANGED")
                return await run_in_threadpool(self._enqueue, project, identity, replace(
                    job, file_size=staged.size, content_hash=staged.content_hash))
            except BaseException:
                store.discard(identity)
                raise

    def _enqueue(self, project: UUID, identity: UUID, job: NewJob) -> dict[str, Any]:
        with self._session() as session:
            jobs.insert(session, project, job, identity=identity)
            row = jobs.view(jobs.get(session, project, identity))
        self._submit(project, identity)
        return row

    def reindex(self, project_id: str, document_id: str | None, *, actor: str) -> dict[str, Any]:
        project, _ = self._project(project_id)
        target = documents.uuid_or_missing(document_id) if document_id else None
        with self._session() as session:
            if target:
                documents.association(session, project, target)
        self._projects.project_into_corpus(project)
        return self._enqueue(project, uuid4(), NewJob("REINDEX", actor, target=target))

    def retry(self, project_id: str, job_id: str) -> dict[str, Any]:
        identity = documents.uuid_or_missing(job_id)
        with self._scope(project_id) as (session, project):
            jobs.requeue(session, project, identity)
            row = jobs.view(jobs.get(session, project, identity))
        self._submit(project, identity)
        return row

    def cancel(self, project_id: str, job_id: str) -> dict[str, Any]:
        identity = documents.uuid_or_missing(job_id)
        with self._scope(project_id) as (session, project):
            jobs.cancel(session, project, identity)
            row = jobs.view(jobs.get(session, project, identity))
        with suppress(PermissionError):  # just being read: the thread of the job discards it (``_run``)
            self.staging.discard(identity)
        return row

    # -- the background thread ---------------------------------------------------------------------------------------------
    def _running(self) -> set[UUID]:
        with self._lock:
            return set(self._active)

    def _submit(self, project: UUID, identity: UUID) -> None:
        with self._lock:
            if self._pool is None:
                self._pool = WorkerPool(WORKERS, "pados-knowledge")
            self._active.add(identity)
            self._pool.submit(self._run, project, identity)
        self._heartbeat.ensure(HEARTBEAT_SECONDS)

    def _beat(self) -> bool:
        """Also for jobs that only wait: another process (server or terminal) must see that this one still has them."""
        owned = self._running()
        if owned:
            with self._session() as session:
                jobs.beat(session, owned)
        return bool(owned)

    def close(self) -> None:
        """Wait for every accepted job (tests)."""
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.close()

    def dispose(self) -> None:
        """Close the database connections of a service that only read (one job, one request)."""
        with self._lock:
            engine, self._engine = self._engine, None
        if engine is not None:
            engine.dispose()

    def stop(self) -> None:
        """The server ends: drop what waits, wait for nothing. ``mark_interrupted`` reports the open rows later."""
        with self._lock:
            pool, self._pool = self._pool, None
            if pool is not None:
                self._active -= {identity for _, identity in pool.stop()}

    def _run(self, project: UUID, identity: UUID) -> None:
        try:
            for attempt in range(MAX_ATTEMPTS):
                error = self._attempt(project, identity)
                if error is None:
                    return
                with self._session() as session:
                    if not jobs.fail(session, identity, error):
                        if jobs.get(session, project, identity)["status"] == "CANCELLED":
                            self.staging.discard(identity)
                        return  # cancelled, or declared interrupted
                    if error.code not in AUTOMATIC_RETRY or attempt + 1 == MAX_ATTEMPTS:
                        if not error.retryable:
                            self.staging.discard(identity)
                        return
                    session.commit()
                    jobs.requeue(session, project, identity)
                self._sleep(RETRY_SECONDS[attempt])
        except KnowledgeError as exc:  # the database went away: the row turns into "interrupted" once it is stale
            _LOG.warning("knowledge.job_abandoned", job_id=str(identity), error_code=exc.code)
        finally:
            with self._lock:
                self._active.discard(identity)

    def _attempt(self, project: UUID, identity: UUID) -> KnowledgeError | None:
        try:
            with self._session() as session:
                if not jobs.start(session, identity):
                    return None  # cancelled while it waited
                row = dict(jobs.get(session, project, identity))
            if row["kind"] == "IMPORT":
                self._import(project, identity, row)
            else:
                reason = self._embed(project, identity, row["target_document_id"])
                if reason and reason != TEXT_REFUSED:
                    raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED") if reason not in indexing.NO_MODEL else _NoModel(reason)
                self._finish(identity, "REINDEXED", _not_read(reason))
        except _NoModel as exc:
            self._finish(identity, "KEYWORD_ONLY", _not_read(exc.reason))
        except KnowledgeError as exc:
            _LOG.info("knowledge.job_failed", job_id=str(identity), error_code=exc.code)
            return exc
        except Exception as exc:  # noqa: BLE001 - the job row must end in a state a person can act on
            _LOG.error("knowledge.job_error", job_id=str(identity), error_type=type(exc).__name__)
            return KnowledgeError("KNOWLEDGE_PROCESSING_FAILED")
        return None

    def _report(self, identity: UUID, stage: str, done: int = 0, total: int = 0) -> None:
        with self._session() as session:
            jobs.report(session, identity, stage, done, total)

    def _look(self, identity: UUID, done: int, total: int) -> None:
        """Before each page of a scan: how far it is, and whether a person cancelled it. A database that is away for a moment does
        not undo the pages that are read."""
        try:
            self._report(identity, "READING", done, total)
        except KnowledgeError as exc:
            if exc.code == "KNOWLEDGE_INTERRUPTED":
                raise

    def _finish(self, identity: UUID, outcome: str, warnings: list[str]) -> None:
        with self._session() as session:
            jobs.succeed(session, identity, outcome, warnings)

    def _embed(self, project: UUID, identity: UUID, document: UUID | None) -> str | None:
        with self._session() as session:
            return indexing.embed_missing(session, project, document, self.embedder,
                                          lambda done, total: self._report(identity, "EMBEDDING", done, total))

    def _import(self, project: UUID, identity: UUID, row: dict[str, Any]) -> None:
        document, outcome, warnings = row["result_document_id"], row["outcome"], list(row["warnings"] or ())
        if document is None:  # otherwise an earlier attempt stored it and only the embedding is left
            self._report(identity, "SCANNING")
            data = self.staging.read(identity, row["content_hash"])
            scanned = staging.scan(self._settings, data)
            self._report(identity, "READING")
            item = format_of(row["file_name"])
            extraction = extract(item, data, self.ocr, lambda done, total: self._look(identity, done, total))
            self._report(identity, "STORING")
            title = row["title"] or extraction.title or Path(row["file_name"]).stem
            provenance = Provenance(row["file_name"], title, row["created_by"],
                                    DataClassification(row["classification"]), scanned,
                                    extraction.parser_version, tuple(extraction.warnings))
            limit, floor = self.library.room_for_originals(project), self._projects.level(project)
            place = FolderPlace(row["source_folder"], row["source_path"], floor) if row["source_path"] else None
            content = NewContent(item, row["content_hash"], len(data), extraction)
            with self._session() as session:
                document, outcome, warnings = self._store(session, row, content, provenance, place, floor)
                not_kept = originals.keep(session, project, document, row["content_hash"], data, actor=row["created_by"],
                                          limit=limit)
                warnings += [not_kept] if not_kept else []
                jobs.published(session, identity, document, existed=outcome != "NEW_DOCUMENT", outcome=outcome,
                               warnings=warnings)
        reason = self._embed(project, identity, document)
        self._finish(identity, outcome, [*warnings, *_not_read(reason)])
        self.staging.discard(identity)

    @staticmethod
    def _store(session: Session, row: dict[str, Any], content: NewContent, provenance: Provenance,
               place: FolderPlace | None, floor: DataClassification) -> tuple[UUID, str, list[str]]:
        """(document, outcome, warnings) of the bytes of one job, read again or stored."""
        project, target, warnings = row["project_id"], row["target_document_id"], list(content.extraction.warnings)
        if again := read_again(session, project, content, provenance, target, floor, place):
            return again[0], again[1], [*warnings, _AGAIN[again[1]]]
        document, existed = publish(session, project, content, provenance, target, place)
        return document, "NEW_VERSION" if existed else "NEW_DOCUMENT", warnings


def _not_read(reason: str | None) -> list[str]:
    if reason is None:
        return []
    return ["PASSAGES_BY_WORDS_ONLY"] if reason == TEXT_REFUSED else [f"EMBEDDING_UNAVAILABLE:{reason}"]


_AGAIN = {"READ_AGAIN": "READ_AGAIN", "NEW_VERSION": "READ_DIFFERENTLY"}  # outcome of ``read_again`` to its warning


class _NoModel(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason
