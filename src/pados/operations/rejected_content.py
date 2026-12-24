# SPDX-License-Identifier: AGPL-3.0-only
"""The stored content of rejected results, as one more kind of ``record_cleanup``.

A result that failed, or whose answer did not have the agreed form, keeps its answer in the object store. Once the retention
window since that moment is over, a person may delete this content. ``pados.lifecycle.purge`` decides and deletes: the proof
database must show that the result was rejected and that nothing accepted uses the same content. The record of the result,
its hash and a tombstone stay. A result that a person refused, or that still waits for a decision, is not touched.

What the person sees is one plan, and exactly this plan is carried out; every item is checked again before it goes. A
deletion that an earlier interruption left half done is finished first, by its own record, never by a guess.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from pados.config import Settings, lane_settings
from pados.control.resource_summary import load_policy
from pados.install.home import optional_file
from pados.lifecycle.purge import ItemStatus, PurgePlan, RecoveryStatus, apply_purge, plan_purge, recover_pending
from pados.lifecycle.rejection import ProofRejectionAuthority
from pados.lifecycle.retention import DataKind, RetentionPolicy
from pados.lifecycle.tombstones import TombstoneLedger
from pados.logging_config import get_logger
from pados.operations.record_cleanup import RecordsRefused, RecordStore

FILE = "rejected-content.jsonl"
_LOG = get_logger("pados.operations.rejected_content")
_CANDIDATES = text(
    "SELECT DISTINCT o.content_hash FROM state_proof_objects o JOIN state_proof_results r ON r.output_object_id = o.id "
    "WHERE o.object_kind = 'RESULT_PAYLOAD' AND r.status IN ('FAILED', 'INVALID_SCHEMA') ORDER BY o.content_hash")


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
            except SQLAlchemyError:
                raise RecordsRefused("RECORDS_DATABASE_NOT_AVAILABLE") from None
            self._plan = plan_purge([], now=self.now, policy=self.policy, candidates=candidates, object_root=self.root,
                                    authority=ProofRejectionAuthority(self.engine))
        return self._plan

    def expired(self) -> int:
        return len(self.plan().items) + (len(self._tombstones().pending()) if self.ledger.exists() else 0)

    def delete(self) -> int:
        """Called only after the person typed the name of the kind under the number that ``expired`` gave."""
        plan, authority, tombstones = self.plan(), ProofRejectionAuthority(self.engine), self._tombstones()
        removed = 0
        for earlier in sorted(self._unfinished()):
            for found in recover_pending(tombstones, object_root=self.root, authority=authority, approved_plan_hash=earlier,
                                         now=self.now):
                removed += found.status is RecoveryStatus.RECOVERED_COMPLETED
                _LOG.info("operations.rejected_content.recovered", artifact_hash=found.artifact_hash, status=found.status.value)
        done = apply_purge(plan, approved_plan_hash=plan.plan_hash, now=self.now, authority=authority, tombstones=tombstones)
        for item in done.outcomes:
            if item.status is not ItemStatus.PAYLOAD_PURGED:
                _LOG.warning("operations.rejected_content.kept", item=item.relpath, status=item.status.value)
        return removed + sum(item.status is ItemStatus.PAYLOAD_PURGED for item in done.outcomes)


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
