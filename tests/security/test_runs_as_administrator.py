# SPDX-License-Identifier: AGPL-3.0-only
"""A process with administrator rights contains nothing, so it reads no files. The person must hear that this is the reason."""
from __future__ import annotations

from pathlib import Path

import pytest

from pados.execution import rlimit_exec
from pados.execution.bounded_process import BoundedRunError, RunFailure
from pados.execution.windows_job import ContainedFailure, ContainedRun
from pados.extensions import terminal
from pados.extensions.store import ExtensionError
from pados.install import doctor
from pados.mcp_gateway import containment
from pados.project_knowledge import extraction
from pados.project_knowledge.errors import AUTOMATIC_RETRY, KnowledgeError
from pados.project_knowledge.tools import ToolError

CODE = "KNOWLEDGE_RUNS_AS_ADMINISTRATOR"


@pytest.fixture(params=["PRIVILEGED_ELEVATED", None])
def refusal(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str | None:
    monkeypatch.setattr(rlimit_exec, "privilege_refusal", lambda: request.param)
    return request.param  # type: ignore[no-any-return]


def _raise(error: Exception) -> None:
    raise error


def test_an_import_names_the_reason(refusal: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extraction, "run_bounded", lambda *_a, **_k: _raise(BoundedRunError(RunFailure.ISOLATION_UNAVAILABLE)))
    with pytest.raises(KnowledgeError) as caught:
        extraction._worker_reply(type("Item", (), {"kind": "text"})(), b"x")
    assert caught.value.code == (CODE if refusal else "KNOWLEDGE_ISOLATION_UNAVAILABLE")
    assert CODE not in AUTOMATIC_RETRY  # the person must do something first


def test_a_picture_names_the_reason(refusal: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extraction, "load_tools", lambda: type("Tools", (), {"ocr": None})())
    with pytest.raises(KnowledgeError) as caught:
        extraction._recognized(None, lambda _reader: _raise(ToolError("OCR_FAILED")))  # type: ignore[arg-type]
    assert caught.value.code == (CODE if refusal else "OCR_FAILED")


def test_another_failure_keeps_its_code_also_then(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rlimit_exec, "privilege_refusal", lambda: "PRIVILEGED_ELEVATED")
    assert extraction._refused("KNOWLEDGE_PARSE_TIMEOUT").code == "KNOWLEDGE_PARSE_TIMEOUT"


def test_an_mcp_server_names_the_reason(refusal: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(containment, "interpreter_command", lambda argv, env: (argv, env))
    monkeypatch.setattr(containment, "run_contained",
                        lambda *_a, **_k: ContainedRun(ContainedFailure.ISOLATION_UNAVAILABLE, None, b"", 0))
    with pytest.raises(ExtensionError) as caught:
        containment._windows(["x"], {}, b"", 1.0)
    assert caught.value.code == ("MCP_RUNS_AS_ADMINISTRATOR" if refusal else "MCP_ISOLATION_UNAVAILABLE")


def test_the_command_says_it_in_both_languages(capsys: pytest.CaptureFixture[str]) -> None:
    import typer

    with pytest.raises(typer.Exit):
        terminal.fail("MCP_RUNS_AS_ADMINISTRATOR")
    said = capsys.readouterr().err
    assert said.startswith("MCP_RUNS_AS_ADMINISTRATOR\n") and "start it normally" in said and "以一般方式啟動" in said


def test_doctor_says_it_only_then(refusal: str | None) -> None:
    found = doctor.check_rights()
    assert [item["code"] for item in found] == (["RUNS_AS_ADMINISTRATOR"] if refusal else [])
    assert not found or ("administrator" in found[0]["summary"] and "系統管理員" in found[0]["summary"])


def test_the_page_has_words_for_it_in_both_languages() -> None:
    words = (Path(__file__).resolve().parents[2] / "web" / "src" / "i18n" / "knowledge.ts").read_text(encoding="utf-8")
    assert words.count(f'"error.{CODE}": ') == 2
