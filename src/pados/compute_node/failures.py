# SPDX-License-Identifier: AGPL-3.0-only
"""How a node job failed: the exception the provider raises and the bounded evidence it carries."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from pados.compute_node.backends import safe_detail
from pados.operability.database_away import DATABASE_UNAVAILABLE

NOT_PLAIN_TEXT = "DEVICE_ANSWER_NOT_PLAIN_TEXT"


class NodeExecutionError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False, failure: dict[str, Any] | None = None,
                 status: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.status = status  # the HTTP status of the node's refusal, if it answered
        self.failure = failure  # diagnostic evidence of a failed node job (never a receipt, never authority)


class NotAllowed(NodeExecutionError):
    """The work must not go to the device, or must end there (``permission.still_allowed``). ``code`` is closed."""


class RecordsAway(NotAllowed):
    """Our own records can not be reached now, so neither the permission nor a cancellation is known. Nothing may be sent
    and no answer taken, as for every ``NotAllowed``; only a caller that waits for a while may ask again."""

    def __init__(self, *, failure: dict[str, Any] | None = None) -> None:
        super().__init__(DATABASE_UNAVAILABLE, failure=failure)


def plain_text(answer: bytes) -> str:
    """The database refuses NUL, and a terminal obeys control characters: such an answer is refused, never repaired."""
    try:
        text = answer.decode("utf-8")
    except UnicodeDecodeError:
        raise NodeExecutionError(NOT_PLAIN_TEXT) from None
    if any(unicodedata.category(one) == "Cc" and one not in "\n\r\t" for one in text):
        raise NodeExecutionError(NOT_PLAIN_TEXT)
    return text


FAILURE_SCHEMA = "pados.compute-node.failure-evidence.v1"
MAX_EVIDENCE_RECORD_CHARS = 32_768
_CODE_UNSAFE = re.compile(r"[^A-Za-z0-9_:.\-]")


def bounded_code(value: object) -> str | None:
    """A node-supplied code as evidence: code characters only, bounded (never free text)."""
    return None if value is None else _CODE_UNSAFE.sub("_", str(value))[:160]


def failure_evidence(request: Mapping[str, Any], record: Mapping[str, Any] | None, terminal: str, code: str, *,
             mac_verified: bool = False) -> dict[str, Any]:
    """Diagnostic evidence of a failed node job: identities, the complete normalized failure code, the backend
    detail re-filtered here (counters and short labels only) and the node record (ids, hashes and codes; never the
    prompt, content or credential). Only a record whose MAC verified is kept whole, as ``signed_record``; any other
    record contributes nothing but its bounded codes."""
    raw_detail = None if record is None else record.get("error_detail")
    signed: dict[str, Any] | None = dict(record) if record is not None and mac_verified else None
    encoded = None if signed is None else json.dumps(signed, sort_keys=True, separators=(",", ":"))
    oversized = encoded is not None and len(encoded) > MAX_EVIDENCE_RECORD_CHARS
    return {
        "schema": FAILURE_SCHEMA, "request_id": request.get("request_id"),
        "job_id": None if record is None else bounded_code(record.get("job_id")), "terminal_state": terminal,
        "job_state": None if record is None else bounded_code(record.get("state")),
        "failure_code": bounded_code(code),
        "backend_error_code": None if record is None else bounded_code(record.get("error_code")),
        "backend_error_detail": safe_detail(raw_detail) if isinstance(raw_detail, dict) else None,
        "execution": request.get("execution"),
        "record_mac_verified": mac_verified, "node_receipt": "NOT_ISSUED_FOR_FAILED_EXECUTION",
        "signed_record": None if oversized else signed,
        "signed_record_sha256": None if encoded is None else hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        "semantic_authority": "NONE",
    }
