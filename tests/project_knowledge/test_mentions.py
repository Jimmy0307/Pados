# SPDX-License-Identifier: AGPL-3.0-only
"""Which stored files count for which project, and the order of the search: files first, databases last."""
from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from pados.install.database import LaneState
from pados.project_knowledge import availability
from pados.project_knowledge.errors import KnowledgeError
from tests.windows_links import create_link_or_skip

PROJECT, OWN_JOB, OTHER_JOB = uuid4(), str(uuid4()), str(uuid4())
EVIDENCE, DIGEST, OWN_OBJECT, OTHER_OBJECT = str(uuid4()), "ab" * 32, "01" * 32, "02" * 32


@pytest.fixture
def projects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    settings = SimpleNamespace(product_object_root=str(tmp_path / "objects"))
    monkeypatch.setattr(availability, "artifact_root", lambda _: tmp_path)
    monkeypatch.setattr(availability, "managed_lanes", lambda _: (SimpleNamespace(name="operational", database="d"),))
    monkeypatch.setattr(availability, "lane_status", lambda *_: SimpleNamespace(state=LaneState.CURRENT))
    monkeypatch.setattr(availability, "lane_settings", lambda *_: settings)
    monkeypatch.setattr(availability, "session_scope", lambda _: nullcontext(None))
    return availability.OperationalProjects(settings)  # type: ignore[arg-type]


def _write(root: Path, where: str, body: str) -> None:
    path = root / where
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


@pytest.mark.parametrize(("where", "own"), [
    (f"worker_jobs/{OWN_JOB}/out/log.txt", True), (f"worker_jobs/{OTHER_JOB}/out/log.txt", False),
    (f"objects/01/01/{OWN_OBJECT}", True), (f"objects/02/02/{OTHER_OBJECT}", False)])
def test_a_digest_in_a_file_counts_for_the_project_of_the_file(projects: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                               where: str, own: bool) -> None:
    order: list[str] = []

    def database(_session: Any, _project: UUID, _wanted: Any) -> Any:
        order.append("database")
        return availability.InDatabase(set(), {OWN_OBJECT}, {OWN_JOB})

    real = availability.places_in_files
    monkeypatch.setattr(availability, "mentioned", database)
    monkeypatch.setattr(availability, "places_in_files", lambda *values: (order.append("files"), real(*values))[1])
    _write(tmp_path, where, f"{EVIDENCE} sha256:{DIGEST}")
    assert projects.mentioned(PROJECT, {EVIDENCE, DIGEST}) == ({EVIDENCE, DIGEST} if own else {EVIDENCE})
    assert order == ["files", "database"]


def test_a_folder_of_the_jobs_that_leads_elsewhere_is_not_read(projects: Any, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, "elsewhere/private.txt", f"someone else's notes {EVIDENCE}")
    create_link_or_skip(tmp_path / "elsewhere", tmp_path / "worker_jobs", directory=True)
    monkeypatch.setattr(availability, "mentioned", lambda *_: availability.InDatabase(set(), set(), set()))
    monkeypatch.setattr(availability, "places_in_files", lambda *_: pytest.fail("files were read"))
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_REFERENCES_UNKNOWN"):
        projects.mentioned(PROJECT, {EVIDENCE})
