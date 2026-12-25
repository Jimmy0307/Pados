# SPDX-License-Identifier: AGPL-3.0-only
"""PADOS reads no document as administrator. A hosted Windows runner is one; there a test of a real reader checks the refusal."""
from __future__ import annotations

import sys
from collections.abc import Callable

import pytest

from pados.capability.adapter import CapabilityAdapterError
from pados.execution import windows_job
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.tools import ToolError

RUNS_AS_ADMINISTRATOR = "KNOWLEDGE_RUNS_AS_ADMINISTRATOR"


def elevated() -> bool:
    return sys.platform == "win32" and windows_job.elevated()


def refused_because_elevated(read: Callable[[], object], code: str = RUNS_AS_ADMINISTRATOR) -> bool:
    """False: the test goes on and reads. True: this process is an administrator, and ``read`` was refused with ``code``."""
    if not elevated():
        return False
    with pytest.raises((KnowledgeError, ToolError, CapabilityAdapterError)) as refused:
        read()
    assert refused.value.code == code
    return True
