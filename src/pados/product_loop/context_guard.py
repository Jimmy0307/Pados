# SPDX-License-Identifier: AGPL-3.0-only
"""What a run may keep of its context (F-20).

A caller's own context is checked before the run exists: a prohibited field, a credential or an unbounded structure is
refused, so nothing of it reaches the contract, the maker or the object store. The context PADOS builds itself replaces
the caller's when an approved workspace is configured; it is project text, so a credential in it does not stop the run,
but the stored copy keeps a marker in its place.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pados.execution.context import redact
from pados.lifecycle.minimization import DataMinimizationViolation, assert_minimized
from pados.product_loop.authorization import ProductAuthorizationError

CONTEXT_NOT_MINIMIZED = "CONTEXT_NOT_MINIMIZED"
_MAX_STRING = 20_000


def assert_context_minimized(context: Mapping[str, Any]) -> None:
    try:
        assert_minimized(context, max_string=_MAX_STRING)
    except DataMinimizationViolation as error:
        # The code only: the path names the caller's own fields and may itself hold what was refused.
        raise ProductAuthorizationError(CONTEXT_NOT_MINIMIZED) from error


def without_credentials(value: Any) -> Any:
    """A copy in which every string that holds credential-shaped material is replaced by the redaction marker."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, Mapping):
        return {redact(str(key)): without_credentials(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [without_credentials(item) for item in value]
    return value
