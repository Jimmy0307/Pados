# SPDX-License-Identifier: AGPL-3.0-only
"""The OCR pack's two contained workers: PDF parsing and operator engine bindings.

Both run through Core's bounded runner (``pados.execution.bounded_process``), launched as
``sys.executable -I -B -m``: PDF parsing in ``pados.packs.ocr._pdf_worker`` and operator engine bindings in
``pados.packs.ocr._binding_worker``. Each returns bounded canonical JSON that is validated here. Every failure is a
closed code; no child output, stderr or exception text is ever surfaced.
"""
from __future__ import annotations

import json
import math
import re
import sys
from collections.abc import Mapping, Sequence
from typing import Any

from pados.capability.adapter import CapabilityAdapterError
from pados.execution.bounded_process import (
    MAX_HEADER_BYTES,
    BoundedRun,
    BoundedRunError,
    ProcessBudget,
    RunFailure,
    isolation_refusal,
    limits_token,
    minimal_environment,
    run_bounded,
)

PDF_WORKER_MODULE = "pados.packs.ocr._pdf_worker"
BINDING_WORKER_MODULE = "pados.packs.ocr._binding_worker"
WORKER_EXIT_BUDGET = 3  # the worker caught MemoryError (kept in sync with _pdf_worker.EXIT_BUDGET)

OCR_SOURCE_TOO_LARGE = "OCR_SOURCE_TOO_LARGE"
OCR_PARSE_BUDGET_EXCEEDED = "OCR_PARSE_BUDGET_EXCEEDED"
OCR_PARSE_TIMEOUT = "OCR_PARSE_TIMEOUT"
OCR_DISK_FULL = "OCR_DISK_FULL"  # make room, then the same attempt may succeed
OCR_PARSE_FAILED = "OCR_PARSE_FAILED"
OCR_DECODE_BUDGET_EXCEEDED = "OCR_DECODE_BUDGET_EXCEEDED"
OCR_ISOLATION_UNAVAILABLE = "OCR_ISOLATION_UNAVAILABLE"
# Closed codes a PDF worker may report; anything else becomes OCR_PARSE_FAILED.
WORKER_CODES = frozenset({"PDF_ENCRYPTED", "PDF_UNREADABLE", "PAGE_RANGE_OUT_OF_BOUNDS", "PAGE_COUNT_UNSUPPORTED",
                          "FIGURES_TOO_MANY", "MANIFEST_PAGE_COUNT_MISMATCH", OCR_PARSE_BUDGET_EXCEEDED,
                          OCR_DECODE_BUDGET_EXCEEDED})

PDF_PARSE_BUDGET = ProcessBudget()


def isolation_unavailable_reason() -> str | None:
    """``OCR_ISOLATION_UNAVAILABLE`` where no child can be contained (see ``isolation_refusal``)."""
    return OCR_ISOLATION_UNAVAILABLE if isolation_refusal() is not None else None


# --- isolated PDF parsing ----------------------------------------------------------------------

def pdf_worker_command(budget: ProcessBudget) -> list[str]:
    """``sys.executable -I -B -m <worker> <limits>``: isolated mode (no user site, no env, no cwd), no .pyc
    writes; the worker applies ``<limits>`` itself before it reads anything."""
    return [sys.executable, "-I", "-B", "-m", PDF_WORKER_MODULE, limits_token(budget)]


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


_PARSE_CODES = {RunFailure.START_FAILED: OCR_PARSE_FAILED, RunFailure.TIMEOUT: OCR_PARSE_TIMEOUT,
                RunFailure.STDOUT_LIMIT: OCR_PARSE_BUDGET_EXCEEDED,
                RunFailure.STDERR_LIMIT: OCR_PARSE_BUDGET_EXCEEDED,
                RunFailure.RESOURCE_LIMIT: OCR_PARSE_BUDGET_EXCEEDED,
                RunFailure.DISK_FULL: OCR_DISK_FULL,
                RunFailure.ISOLATION_UNAVAILABLE: OCR_ISOLATION_UNAVAILABLE,
                RunFailure.EXECUTABLE_INVALID: OCR_ISOLATION_UNAVAILABLE}


def _decode_reply(stdout: bytes) -> dict[str, Any] | None:
    try:
        reply = json.loads(stdout.decode("ascii"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(reply, dict) or canonical_json(reply) != stdout:
        return None
    return reply


def isolated_pdf(operation: str, payload: bytes, request: Mapping[str, Any], *,
                 budget: ProcessBudget = PDF_PARSE_BUDGET) -> dict[str, Any]:
    """Run one PDF operation in the worker; returns its validated ``result`` or raises a closed code."""
    unavailable = isolation_unavailable_reason()
    if unavailable is not None:
        raise CapabilityAdapterError(unavailable)
    if len(payload) > budget.max_input_bytes:
        raise CapabilityAdapterError(OCR_SOURCE_TOO_LARGE)
    header = canonical_json({**request, "op": operation, "max_page_text_bytes": budget.max_page_text_bytes,
                             "max_text_bytes": budget.max_text_bytes,
                             "max_stream_bytes": budget.max_page_content_bytes,
                             "max_content_bytes": budget.max_content_bytes,
                             "max_declared_stream_bytes": budget.max_input_bytes,
                             "max_xobjects_per_page": budget.max_xobjects_per_page,
                             "max_xobjects": budget.max_xobjects})
    if len(header) > MAX_HEADER_BYTES:
        raise CapabilityAdapterError(OCR_PARSE_FAILED)
    code: str | None = None
    run: BoundedRun | None = None
    try:
        run = run_bounded(pdf_worker_command(budget), stdin=header + b"\n" + payload, env=minimal_environment(),
                          budget=budget, self_limiting=True, confined=True)
    except BoundedRunError as exc:
        code = _PARSE_CODES[exc.reason]
    if run is None or code is not None:
        raise CapabilityAdapterError(code or OCR_PARSE_FAILED, retryable=code in {OCR_PARSE_TIMEOUT, OCR_DISK_FULL})
    if run.returncode != 0:
        raise CapabilityAdapterError(OCR_PARSE_BUDGET_EXCEEDED if run.returncode == WORKER_EXIT_BUDGET
                                     else OCR_PARSE_FAILED)
    reply = _decode_reply(run.stdout)
    if reply is None or set(reply) not in ({"ok", "result"}, {"ok", "code"}):
        raise CapabilityAdapterError(OCR_PARSE_FAILED)
    if reply["ok"] is not True:
        refused = reply.get("code")
        raise CapabilityAdapterError(refused if isinstance(refused, str) and refused in WORKER_CODES
                                     else OCR_PARSE_FAILED)
    result = reply.get("result")
    if not isinstance(result, dict):
        raise CapabilityAdapterError(OCR_PARSE_FAILED)
    return result


# --- isolated engine bindings (operator module:function, never in-process) -----------------------

BINDING_TARGET = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}(\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,7}"
                            r":[A-Za-z_][A-Za-z0-9_]{0,63}")
_BINDING_RUN_CODES = {RunFailure.START_FAILED: "ENGINE_START_FAILED", RunFailure.TIMEOUT: "ENGINE_TIMEOUT",
                      RunFailure.STDOUT_LIMIT: "ENGINE_OUTPUT_TOO_LARGE",
                      RunFailure.STDERR_LIMIT: "ENGINE_OUTPUT_TOO_LARGE",
                      RunFailure.RESOURCE_LIMIT: "ENGINE_BUDGET_EXCEEDED",
                      RunFailure.DISK_FULL: OCR_DISK_FULL,
                      RunFailure.ISOLATION_UNAVAILABLE: OCR_ISOLATION_UNAVAILABLE,
                      RunFailure.EXECUTABLE_INVALID: OCR_ISOLATION_UNAVAILABLE}


def binding_worker_command(target: str, budget: ProcessBudget) -> list[str]:
    """``sys.executable -I -B -m <binding worker> <limits> <module:function>``; the worker applies
    ``<limits>`` before it reads stdin or imports the operator module."""
    return [sys.executable, "-I", "-B", "-m", BINDING_WORKER_MODULE, limits_token(budget), target]


def isolated_binding(target: str, payload: bytes, request: Mapping[str, Any], *, env: Mapping[str, str],
                     budget: ProcessBudget, codes: frozenset[str]) -> dict[str, Any]:
    """Run an operator engine binding (``module:function``) in the binding worker under ``budget``.

    The binding is a program of the operator that may need its own files, a GPU or a server, so it is the one child that
    is not ``confined``: on Windows it keeps the Job Object and the Low integrity only.

    Returns the binding's validated JSON object (the caller validates it as ``ocr.engine-result/v1``)
    or raises a closed code: the run failures above, ``ENGINE_BUDGET_EXCEEDED`` (MemoryError in the
    child), ``ENGINE_OUTPUT_INVALID`` (no canonical object), one of ``codes`` reported by the binding,
    else ``ENGINE_FAILED``.
    """
    unavailable = isolation_unavailable_reason()
    if unavailable is not None:
        raise CapabilityAdapterError(unavailable)
    if not BINDING_TARGET.fullmatch(target):
        raise CapabilityAdapterError("ENGINE_FAILED")
    if len(payload) > budget.max_input_bytes:
        raise CapabilityAdapterError(OCR_SOURCE_TOO_LARGE)
    header = canonical_json(dict(request))
    if len(header) > MAX_HEADER_BYTES:
        raise CapabilityAdapterError("ENGINE_FAILED")
    code: str | None = None
    run: BoundedRun | None = None
    try:
        run = run_bounded(binding_worker_command(target, budget), stdin=header + b"\n" + payload, env=env,
                          budget=budget, self_limiting=True)
    except BoundedRunError as exc:
        code = _BINDING_RUN_CODES[exc.reason]
    if run is None or code is not None:
        raise CapabilityAdapterError(code or "ENGINE_FAILED", retryable=code == "ENGINE_TIMEOUT")
    if run.returncode != 0:
        raise CapabilityAdapterError("ENGINE_BUDGET_EXCEEDED" if run.returncode == WORKER_EXIT_BUDGET
                                     else "ENGINE_FAILED")
    reply = _decode_reply(run.stdout)
    if reply is None or set(reply) not in ({"ok", "result"}, {"ok", "code"}):
        raise CapabilityAdapterError("ENGINE_OUTPUT_INVALID")
    if reply["ok"] is not True:
        refused = reply.get("code")
        closed = refused if isinstance(refused, str) and refused in codes else "ENGINE_FAILED"
        raise CapabilityAdapterError(closed, retryable=closed == "ENGINE_TIMEOUT")
    result = reply.get("result")
    if not isinstance(result, dict):
        raise CapabilityAdapterError("ENGINE_OUTPUT_INVALID")
    return result


def as_int(value: Any, *, low: int = 0, high: int = 1_000_000) -> int:
    """A worker integer field (bool rejected) inside ``[low, high]``, else OCR_PARSE_FAILED."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise CapabilityAdapterError(OCR_PARSE_FAILED)
    return int(value)


def as_dimension(value: Any) -> float | None:
    """A worker page dimension: ``None`` or a finite non-negative float."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise CapabilityAdapterError(OCR_PARSE_FAILED)
    return float(value)


def as_list(value: Any, *, max_items: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > max_items:
        raise CapabilityAdapterError(OCR_PARSE_FAILED)
    return value


def as_row(value: Any, size: int) -> list[Any]:
    """A worker tuple encoded as a JSON list of exactly ``size`` items."""
    if not isinstance(value, list) or len(value) != size:
        raise CapabilityAdapterError(OCR_PARSE_FAILED)
    return value


def page_rows(value: Any, size: int, expected: Sequence[int]) -> list[tuple[int, list[Any]]]:
    """Per-page worker rows ``[page_number, ...]`` that must cover exactly ``expected``, in order."""
    rows = [as_row(row, size) for row in as_list(value, max_items=len(expected))]
    numbers = [as_int(row[0], low=1, high=100_000) for row in rows]
    if numbers != list(expected):
        raise CapabilityAdapterError(OCR_PARSE_FAILED)
    return [(number, row[1:]) for number, row in zip(numbers, rows, strict=True)]


__all__ = ["OCR_DECODE_BUDGET_EXCEEDED", "OCR_DISK_FULL", "OCR_ISOLATION_UNAVAILABLE", "OCR_PARSE_BUDGET_EXCEEDED", "OCR_PARSE_FAILED",
           "OCR_PARSE_TIMEOUT", "OCR_SOURCE_TOO_LARGE", "PDF_PARSE_BUDGET", "binding_worker_command",
           "isolated_binding", "isolated_pdf", "isolation_unavailable_reason", "pdf_worker_command"]
