# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""Memory search in Chinese and English, the token estimate, and freshness against the source, on PostgreSQL."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.memory import service
from pados.memory.freshness import SourceState, check_source
from pados.memory.packet import assemble_context_packet
from pados.memory.retrieval import RetrievalRequest, search_memory
from pados.models.context_memory import MemoryCandidate
from pados.runtime_plane.tokens import estimate_tokens
from tests.integration.test_rc2_approval_binding_postgres import _project, session  # noqa: F401


def remember(session: Session, project: str, title: str, summary: str, *, confirm: bool = True, **extra: Any) -> str:
    values: dict[str, Any] = {"memory_type": "semantic", "source_type": "observation", "source_uri": f"obs:{uuid4()}",
                              "origin_type": "HUMAN", "actor_type": "HUMAN", "actor_id": "tester", **extra}
    memory = service.add_memory_record(session, project_id=project, title=title, content_summary=summary, **values)
    if confirm:
        service.promote_memory(session, memory_id=memory, project_id=project, expected_authority_version=1,
                               authority_state="HUMAN_CONFIRMED", actor_type="HUMAN", actor_id="tester",
                               promotion_gate="test")
    return memory


def find(session: Session, project: str, query: str) -> list[MemoryCandidate]:
    return search_memory(session, RetrievalRequest(project_id=project, query=query, purpose="test", max_tokens=2400))


@pytest.fixture
def project(session: Session, tmp_path: Path) -> str:
    return _project(session, tmp_path / "ws")


def test_a_chinese_question_finds_the_chinese_memory(session: Session, project: str) -> None:
    backup = remember(session, project, "備份規則", "每天晚上十點備份資料庫，保留三十天。")
    remember(session, project, "Release rule", "Tag the release after the tests pass.")
    remember(session, project, "會議室", "週三下午在二樓開會。")
    found = find(session, project, "資料庫什麼時候備份？")
    assert [item.memory_id for item in found] == [backup]
    assert found[0].retrieval_reason == "cjk_lexical"


def test_relevance_decides_between_chinese_memories_of_equal_standing(session: Session, project: str) -> None:
    remember(session, project, "資料庫位置", "資料庫在本機。")
    best = remember(session, project, "備份時間", "資料庫每天晚上備份一次。")
    assert find(session, project, "資料庫每天什麼時候備份")[0].memory_id == best


def test_a_long_chinese_question_keeps_its_last_words(session: Session, project: str) -> None:
    wanted = remember(session, project, "印表機", "印表機的碳粉放在三樓櫃子。")
    question = "請問我們公司在今年度的專案管理系統升級以及網路設備汰換之後同仁如果需要列印大量文件時應該到哪裡拿碳粉"
    assert wanted in [item.memory_id for item in find(session, project, question)]


def test_a_mixed_question_uses_both_scripts(session: Session, project: str) -> None:
    chinese = remember(session, project, "部署步驟", "部署前先執行測試。")
    english = remember(session, project, "Pipeline", "The pipeline deploys on Friday.")
    assert {chinese, english} <= {item.memory_id for item in find(session, project, "部署 pipeline")}


def test_full_width_and_wildcard_characters_are_plain_text(session: Session, project: str) -> None:
    wide = remember(session, project, "ＡＰＩ 金鑰輪替", "每季輪替一次。")
    remember(session, project, "無關", "完全不同的內容。")
    assert [item.memory_id for item in find(session, project, "API輪替")] == [wide]
    assert find(session, project, "％＿符號") == []


def test_english_results_are_what_they_were(session: Session, project: str) -> None:
    exact = remember(session, project, "Backup rule", "Databases are backed up nightly.")
    remember(session, project, "Printer", "Toner is on the third floor.")
    stemmed = find(session, project, "database backup")
    assert [item.memory_id for item in stemmed] == [exact] and stemmed[0].retrieval_reason == "exact_fts"
    relaxed = find(session, project, "nightly unicorn")
    assert [item.memory_id for item in relaxed] == [exact] and relaxed[0].retrieval_reason == "relaxed_fts"


def test_search_stays_inside_the_project(session: Session, project: str, tmp_path: Path) -> None:
    other = _project(session, tmp_path / "other")
    remember(session, other, "備份規則", "別的專案的備份規則。")
    assert find(session, project, "備份規則") == []


def test_worker_context_uses_the_same_search_and_the_shared_estimate(session: Session, project: str) -> None:
    remember(session, project, "備份規則", "每天晚上十點備份資料庫，保留三十天。")
    remember(session, project, "備份草稿", "備份可能改到早上。", confirm=False)
    packet = assemble_context_packet(session, request=RetrievalRequest(
        project_id=project, query="資料庫備份", purpose="worker-job", max_tokens=2400), request_id="r-1")["context_packet"]
    assert [item["title"] for item in packet["verified_facts"]] == ["備份規則"]
    assert packet["excluded_sources"][0]["reason"] == "AUTHORITY_NOT_PROMOTED"
    expected = estimate_tokens("備份規則\n每天晚上十點備份資料庫，保留三十天。")
    assert packet["verified_facts"][0]["estimated_tokens"] == expected
    assert packet["provenance"]["multilingual_status"] == "cjk_character_pairs"


# --- freshness ---------------------------------------------------------------------------------------------------

def from_file(session: Session, project: str, path: Path, uri: str | None = None) -> str:
    return remember(session, project, "Port rule", "The service listens on port 8088.", source_type="markdown",
                    source_uri=uri or path.as_posix(), source_hash=hashlib.sha256(path.read_bytes()).hexdigest())


def status(session: Session, memory: str) -> str:
    return str(session.execute(text("SELECT freshness_status FROM memory_records WHERE id = CAST(:m AS uuid)"),
                               {"m": memory}).scalar_one())


def root(session: Session, project: str) -> Path:
    return Path(str(session.execute(text("SELECT root_path FROM projects WHERE id = CAST(:p AS uuid)"),
                                    {"p": project}).scalar_one()))


def test_a_changed_source_makes_the_memory_stale_and_keeps_it(session: Session, project: str) -> None:
    source = root(session, project) / "guide.md"
    source.write_bytes(b"port 8088\n")
    memory = from_file(session, project, source)
    assert find(session, project, "port")[0].freshness_status == "CURRENT"
    source.write_bytes(b"port 9000\n")
    assert find(session, project, "port")[0].freshness_status == "STALE"
    assert status(session, memory) == "STALE"
    packet = assemble_context_packet(session, request=RetrievalRequest(
        project_id=project, query="port", purpose="worker-job", max_tokens=2400), request_id="r-2")["context_packet"]
    assert packet["verified_facts"] == [] and packet["excluded_sources"][0]["reason"] == "STALE"


def test_a_missing_source_is_stale_and_new_line_endings_are_not_a_change(session: Session, project: str) -> None:
    source = root(session, project) / "guide.md"
    source.write_bytes(b"one\ntwo\n")
    memory = from_file(session, project, source, uri="guide.md")
    source.write_bytes(b"one\r\ntwo\r\n")
    assert find(session, project, "port")[0].freshness_status == "CURRENT"
    source.unlink()
    assert find(session, project, "port")[0].freshness_status == "STALE" and status(session, memory) == "STALE"


def test_a_source_outside_the_project_is_never_read(session: Session, project: str, tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_bytes(b"x")
    for uri in (str(outside), outside.as_uri(), "../secret.txt", "http://127.0.0.1/x", "obs:1", "\x00", "//host/share/x", "/\\host/share/x",
                "file:////host/share/x"):
        assert check_source(session, project_id=project, source_uri=uri, source_hash="0" * 64) is SourceState.NOT_CHECKED


def test_an_artifact_is_checked_only_in_its_own_project(session: Session, project: str, tmp_path: Path) -> None:
    source = root(session, project) / "report.txt"
    source.write_bytes(b"v1")
    artifact = service.register_artifact(session, project_id=project, path=source, artifact_type="report")
    digest = hashlib.sha256(b"v1").hexdigest()
    uri = f"artifact:{artifact}"
    assert check_source(session, project_id=project, source_uri=uri, source_hash=digest) is SourceState.UNCHANGED
    source.write_bytes(b"v2")
    assert check_source(session, project_id=project, source_uri=uri, source_hash=digest) is SourceState.CHANGED
    other = _project(session, tmp_path / "other")
    assert check_source(session, project_id=other, source_uri=uri, source_hash=digest) is SourceState.NOT_CHECKED
