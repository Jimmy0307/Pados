# SPDX-License-Identifier: AGPL-3.0-only
"""The stored content of rejected results, as one more kind of ``record_cleanup``.

A result that failed, or whose answer did not have the agreed form, keeps its answer in the object store. Once the retention
window since that moment is over, a person may delete this content. ``pados.lifecycle.purge`` decides and deletes: the proof
database must show that the result was rejected and that nothing accepted uses the same content. The record of the result,
its hash and a tombstone stay. A result that a person refused, or that still waits for a decision, is not touched.

What the person sees is one plan, and exactly this plan is carried out; every item is checked again before it goes.

A run that gives the same bytes as an old, rejected answer uses the file that is already there, a moment before its result is
in the database. So the deletion has two steps. First every file is set aside: a run that begins now writes its own file.
Then the command waits, lets every open transaction of a writer end, sees that no run is unfinished, and only then asks the
database again: a file that a result uses goes back, the others are deleted. If it can not be sure, everything goes back.
A command that broke off between the steps is finished, or taken back, by the next one in the same way.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from pados.config import Settings, lane_settings
from pados.control.resource_summary import load_policy
from pados.install.home import optional_file
from pados.lifecycle.locking import exclusive_lock
from pados.lifecycle.purge import ItemStatus, PurgePlan, RecoveryStatus, apply_purge, plan_purge, recover_pending
from pados.lifecycle.rejection import ProofRejectionAuthority, RejectionAuthority, RejectionEvidence
from pados.lifecycle.retention import DataKind, RetentionPolicy
from pados.lifecycle.tombstones import TombstoneLedger
from pados.logging_config import get_logger
from pados.operations.record_cleanup import RecordsRefused, RecordStore

FILE = "rejected-content.jsonl"
_LOG = get_logger("pados.operations.rejected_content")
_CANDIDATES = text(
    "SELECT DISTINCT o.content_hash FROM state_proof_objects o JOIN state_proof_results r ON r.output_object_id = o.id "
    "WHERE o.object_kind = 'RESULT_PAYLOAD' AND r.status IN ('FAILED', 'INVALID_SCHEMA') ORDER BY o.content_hash")

# A run has a row here before it stores an answer, and a report when it is over. One that has not moved for a day broke off.
_UNFINISHED_RUNS = text("SELECT count(*) FROM p6_21h_product_read_index "
                        "WHERE final_report_object_id IS NULL AND updated_at > now() - interval '24 hours'")
# Each writer names its bytes in this table first and holds it until its transaction ends; this waits for all of them.
_BARRIER = text("LOCK TABLE state_proof_objects IN SHARE MODE")
_LOCK_MILLISECONDS = 5000
_LOCK_NOT_AVAILABLE = "55P03"
_SETTLE_SECONDS = 5.0  # between storing the bytes and the row there are only milliseconds
_wait = time.sleep


class _InUse:
    """Everything is needed: with this answer the recovery puts back what was set aside."""

    def rejection_evidence(self, artifact_hash: str) -> RejectionEvidence | None:
        return None

    def referenced_by_accepted_state(self, artifact_hash: str) -> bool:
        return True

    def refusal_code(self, artifact_hash: str) -> str:
        return "RECORDS_WORK_IS_RUNNING"


def _refuse(error: SQLAlchemyError) -> NoReturn:
    busy = getattr(getattr(error, "orig", None), "sqlstate", None) == _LOCK_NOT_AVAILABLE
    raise RecordsRefused("RECORDS_WORK_IS_RUNNING" if busy else "RECORDS_DATABASE_NOT_AVAILABLE") from None


@dataclass
class _RejectedContent:
    """One look at the store; the plan of the first look is the one that is carried out."""

    engine: Engine
    root: Path
    ledger: Path
    policy: RetentionPolicy
    now: datetime
    _plan: PurgePlan | None = field(default=None, init=False)

    def _tombstones(self) -> TombstoneLedger:
        return TombstoneLedger(self.ledger)

    def _unfinished(self) -> set[str]:
        """Plans whose deletion was interrupted."""
        return {str(item["plan_hash"]) for item in self._tombstones().pending()} if self.ledger.exists() else set()

    def plan(self) -> PurgePlan:
        if self._plan is None:
            try:
                with self.engine.connect() as connection:
                    candidates = [str(row[0]) for row in connection.execute(_CANDIDATES)]
            except SQLAlchemyError as error:
                _refuse(error)
            self._plan = plan_purge([], now=self.now, policy=self.policy, candidates=candidates, object_root=self.root,
                                    authority=ProofRejectionAuthority(self.engine))
        return self._plan

    def expired(self) -> int:
        return len(self.plan().items) + (len(self._tombstones().pending()) if self.ledger.exists() else 0)

    def _no_run_is_open(self) -> None:
        """Refuses while a run is not finished or a transaction of a writer stays open. Afterwards every result that used a file
        which was set aside before is in the database."""
        try:
            with self.engine.begin() as connection:
                connection.execute(text(f"SET LOCAL lock_timeout = {int(_LOCK_MILLISECONDS)}"))
                connection.execute(_BARRIER)
                unfinished = int(connection.execute(_UNFINISHED_RUNS).scalar_one())
        except SQLAlchemyError as error:
            _refuse(error)
        if unfinished:
            raise RecordsRefused("RECORDS_WORK_IS_RUNNING")

    def _settle(self, authority: RejectionAuthority) -> int:
        """Everything that is set aside is deleted or goes back, by what ``authority`` says of it now."""
        removed, tombstones = 0, self._tombstones()
        for plan_hash in sorted(self._unfinished()):
            for found in recover_pending(tombstones, object_root=self.root, authority=authority, approved_plan_hash=plan_hash, now=self.now):
                removed += found.status is RecoveryStatus.RECOVERED_COMPLETED
                _LOG.info("operations.rejected_content.settled", artifact_hash=found.artifact_hash, status=found.status.value)
        return removed

    def delete(self) -> int:
        """Called only after the person typed the name of the kind under the number that ``expired`` gave."""
        plan, authority = self.plan(), ProofRejectionAuthority(self.engine)
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with exclusive_lock(self.ledger.with_name(f"{self.ledger.name}.deleting.lock")):  # one command at a time
            try:
                self._no_run_is_open()
                done = apply_purge(plan, approved_plan_hash=plan.plan_hash, now=self.now, authority=authority,
                                   tombstones=self._tombstones(), set_aside_only=True)
                _wait(_SETTLE_SECONDS)
                self._no_run_is_open()
            except (RecordsRefused, KeyboardInterrupt):
                self._settle(_InUse())
                raise
            for item in done.outcomes:
                if item.status is not ItemStatus.SET_ASIDE:
                    _LOG.warning("operations.rejected_content.kept", item=item.relpath, status=item.status.value)
            return self._settle(authority)


def rejected_content(settings: Settings, now: datetime | None = None) -> RecordStore | None:
    """None when this installation has no store for results."""
    from pados.state_proof.service import build_proof_engine

    if not settings.product_object_root:
        return None
    root = Path(settings.product_object_root).expanduser()
    if not root.is_dir():
        return None
    if settings.product_database_name == settings.operational_database_name:
        raise RecordsRefused("RECORDS_CONFIGURATION_INVALID")
    policy, status = load_policy(settings)
    if status.startswith("POLICY_INVALID"):
        raise RecordsRefused("STORAGE_POLICY_INVALID")
    engine = build_proof_engine(lane_settings(settings, settings.product_database_name).database_url)
    found = _RejectedContent(engine, root, optional_file(FILE), policy.retention.policy(), now or datetime.now(UTC))
    return RecordStore(DataKind.REJECTED_ARTIFACT_PAYLOAD, root, found.expired, found.delete)
