# SPDX-License-Identifier: AGPL-3.0-only
"""What the approval of a Product Loop run says now, for the maker that would send the work to a device.

``verify_approval`` of the state gateway already decides whether the run may start. This read answers the other
question, again before every send: do the approval and its project still stand, and which devices does its text name.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, text

from pados.control.approval_subject import APPROVAL_EXPIRED, APPROVAL_NOT_APPROVED, APPROVAL_REVOKED

_NOW = text("""
    SELECT a.status, a.proposal_summary, (a.expires_at IS NOT NULL AND a.expires_at <= now()) AS expired,
           p.status AS project_status
    FROM control_approvals a JOIN projects p ON p.id = a.project_id
    WHERE a.id = CAST(:id AS uuid) AND a.project_id = CAST(:project AS uuid)""")


@dataclass(frozen=True)
class ApprovalNow:
    summary: str
    refusal: str | None


ApprovalReader = Callable[[str | None, str], ApprovalNow]


def no_approval(_approval_ref: str | None, _project_id: str) -> ApprovalNow:
    return ApprovalNow("", APPROVAL_NOT_APPROVED)


def approval_reader(engine: Engine) -> ApprovalReader:
    def read(approval_ref: str | None, project_id: str) -> ApprovalNow:
        if approval_ref is None:
            return no_approval(None, project_id)
        with engine.connect() as connection:
            row = connection.execute(_NOW, {"id": str(UUID(approval_ref)), "project": str(UUID(project_id))}).one_or_none()
        if row is None:
            return no_approval(approval_ref, project_id)
        refusal = APPROVAL_REVOKED if row.status == "CANCELLED" else APPROVAL_NOT_APPROVED if row.status != "APPROVED" \
            else APPROVAL_EXPIRED if row.expired \
            else "PROJECT_NOT_ACTIVE" if str(row.project_status).upper() != "ACTIVE" else None
        return ApprovalNow(str(row.proposal_summary), refusal)

    return read
