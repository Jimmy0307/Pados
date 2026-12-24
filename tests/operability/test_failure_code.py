# SPDX-License-Identifier: AGPL-3.0-only
"""What a person sees when a job fails is one of our codes, never the page number of a library's manual."""
import pytest
from sqlalchemy.exc import DataError, OperationalError

from pados.compute_node.failures import NodeExecutionError
from pados.operability.context import failure_code


@pytest.mark.parametrize(("error", "code"), [
    (OperationalError("SELECT 1", {}, Exception("away")), "DATABASE_UNAVAILABLE"),
    (DataError("SELECT 1", {}, Exception("bad")), "MODEL_EXECUTOR_FAILED"),
    (NodeExecutionError("NODE_OFFLINE"), "NODE_OFFLINE"),
    (RuntimeError("text"), "MODEL_EXECUTOR_FAILED"),
])
def test_a_failure_has_a_code_of_ours(error: Exception, code: str) -> None:
    assert failure_code(error, "MODEL_EXECUTOR_FAILED") == code
