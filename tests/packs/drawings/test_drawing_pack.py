# SPDX-License-Identifier: AGPL-3.0-only
"""The capability runs only when it is registered and granted, and it reads the file in the contained process."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "capability"))
from fabric_support import OPERATOR, fabric, template  # noqa: E402

from pados.capability.artifacts import ArtifactRef  # noqa: E402
from pados.capability.executor import ExecutionStatus  # noqa: E402
from pados.capability.pack import register_pack  # noqa: E402
from pados.capability.planner import PlanStatus  # noqa: E402
from pados.capability.task import TaskInput  # noqa: E402
from pados.enterprise.classification import DataClassification  # noqa: E402
from pados.packs.drawings import pack  # noqa: E402
from tests.packs.drawings import drawing_files as dxf  # noqa: E402


def _task(fab: Any, data: bytes) -> Any:
    fab.schemas.register(pack.CONTRACT, f"{pack.NAME}.schema", pack.valid)
    fab.templates.register(template(pack.NAME, [{"stage_id": "read", "capability_id": pack.CAPABILITY,
                                                 "inputs": [{"source": "TASK_INPUT", "name": "file"}]}]))
    source = fab.artifact(data, DataClassification.INTERNAL)
    return fab.task(task_type=pack.NAME, classification=DataClassification.INTERNAL, required_outputs=(pack.CONTRACT,),
                    inputs=(TaskInput(name="file", ref=source, project_id="proj-a", classification=DataClassification.INTERNAL),))


@pytest.mark.parametrize(("data", "status"), [(dxf.text(dxf.plate()), ExecutionStatus.COMPLETED), (b"no drawing", None)], ids=["plate", "broken"])
def test_the_capability_runs_only_when_registered_and_granted(tmp_path: Path, data: bytes, status: ExecutionStatus | None) -> None:
    fab = fabric(tmp_path)
    register_pack(fab.registry, pack.MANIFEST, {pack.NAME: pack.DrawingAdapter()}, operator=OPERATOR)
    task = _task(fab, data)
    assert fab.planner().plan(task).status is not PlanStatus.FEASIBLE  # installed is not authorized
    fab.grants.grant(pack.CAPABILITY)
    result = fab.executor().execute(fab.planner().plan(task), task)
    assert result.status is status if status else result.status is not ExecutionStatus.COMPLETED


def test_the_schema_check_refuses_an_altered_record() -> None:
    record = {"schema": pack.CONTRACT, "input_sha256": "0" * 64, "warnings": [], "passages": [{"text": "x"}]}
    good = pack._canonical(record)
    ref = ArtifactRef(sha256="0" * 64, media_type="application/json", size_bytes=len(good), kind=pack.NAME)
    assert pack.valid([(ref, good)]) and not pack.valid([(ref, json.dumps(record, indent=1).encode())])
    assert not pack.valid([(ref, pack._canonical({**record, "passages": []}))]) and not pack.valid([(ref, b"\xff")])
