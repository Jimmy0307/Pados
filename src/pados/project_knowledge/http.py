# SPDX-License-Identifier: AGPL-3.0-only
"""What the knowledge routes share: their address, who asked, and how a stable code becomes an answer."""
from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from fastapi import Request

from pados.control.security import CONTROL_TOKEN_HEADER
from pados.operability.errors import (
    NEVER_RETRYABLE,
    ErrorCategory,
    PadosError,
    WriteOutcome,
    category_for_status,
)
from pados.project_knowledge.errors import KnowledgeError

T = TypeVar("T")
BASE = "/control/projects/{project_id}/knowledge"
_MESSAGE = "The knowledge request was not completed. The code names the reason."


def declared(error: KnowledgeError) -> PadosError:
    category = category_for_status(error.status)
    if error.status >= 500:
        category = ErrorCategory.DEPENDENCY if error.status == 503 else ErrorCategory.INTERNAL
    return PadosError(error.code, category, message=_MESSAGE, status_code=error.status,
                      retryable=error.retryable and category not in NEVER_RETRYABLE, write_occurred=WriteOutcome.NO,
                      details={"document_id": error.document_id} if error.document_id else None)


def run(call: Callable[[], T]) -> T:
    try:
        return call()
    except KnowledgeError as exc:
        raise declared(exc) from None


def by_token(request: Request) -> bool:
    """``control_auth`` already verified the header when it is present, and refused the request otherwise."""
    return CONTROL_TOKEN_HEADER in request.headers


def actor_of(request: Request) -> str:
    return "operator:control-token" if by_token(request) else "operator:session"
