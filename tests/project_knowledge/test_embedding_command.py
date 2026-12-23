# SPDX-License-Identifier: AGPL-3.0-only
"""``pados model embedding`` and what a search does when the model cannot answer."""
from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pados.cli import embedding as command
from pados.cli.model import model_app
from pados.identity.person import NotConfirmed
from pados.project_knowledge import indexing
from pados.project_knowledge.tools import ComponentPart, ComponentStatus, Progress, ToolError

PART = ComponentPart("MODEL", "model.onnx", "a" * 40, "MIT", "https://huggingface.co/a/model.onnx", 2 * command.MIB, "b" * 64)


class Component:
    def __init__(self, reason: str | None = "MODEL_DIR_MISSING") -> None:
        self.reason, self.error, self.calls = reason, "", list[object]()

    def status(self) -> ComponentStatus:
        return ComponentStatus("test-model", self.reason, "INSTALLED", self.reason or "INSTALLED", "/models",
                               2 * command.MIB if self.reason else 0, 0, 2 * command.MIB, (PART,))

    def install(self, *, source: Path | None, progress: Progress) -> None:
        self.calls.append(source)
        progress("model.onnx", 1, 2)
        if self.error:
            raise ToolError(self.error)
        self.reason = None

    def remove(self) -> None:
        self.calls.append("remove")
        if self.error:
            raise ToolError(self.error)


@pytest.fixture
def component(monkeypatch: pytest.MonkeyPatch) -> Component:
    found = Component()
    monkeypatch.setattr(command, "_component", lambda: found)
    return found


def _run(*arguments: str) -> tuple[int, str]:
    result = CliRunner().invoke(model_app, ["embedding", *arguments])
    return result.exit_code, result.output


def test_status_names_size_source_and_licence_and_changes_nothing(component: Component) -> None:
    code, text = _run("status")
    assert code == 0 and component.calls == []
    for expected in ("MODEL_DIR_MISSING", "test-model", "2 MiB", "MIT", PART.url):
        assert expected in text
    assert json.loads(_run("status", "--json")[1])["parts"][0]["sha256"] == PART.sha256


def test_nothing_is_downloaded_without_a_person_or_the_flag(component: Component, monkeypatch: pytest.MonkeyPatch) -> None:
    code, text = _run("install")
    assert code == 1 and "REFUSED A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in text and PART.url in text
    assert component.calls == []

    def mistyped(_prompt: str, _expected: str) -> str:
        raise NotConfirmed("CONFIRMATION_MISMATCH")

    monkeypatch.setattr(command, "confirmed", mistyped)
    assert _run("install")[0] == 1 and component.calls == []
    monkeypatch.setattr(command, "confirmed", lambda _prompt, _expected: "person")
    code, text = _run("install")
    assert code == 0 and component.calls == [None] and "READY" in text and "Reindex" in text


def test_a_script_accepts_the_licences_itself_and_an_offline_folder_is_passed_on(component: Component, tmp_path: Path) -> None:
    assert _run("install", "--accept-licenses", "--from", str(tmp_path / "missing"))[0] == 1 and component.calls == []
    code, text = _run("install", "--accept-licenses", "--from", str(tmp_path))
    assert code == 0 and component.calls == [tmp_path] and "No network is used" in text
    assert _run("install")[0] == 0 and component.calls == [tmp_path]  # installed already: no question, no work


def test_a_refusal_says_what_to_do(component: Component) -> None:
    component.error = "DOWNLOAD_INTERRUPTED"
    code, text = _run("install", "--accept-licenses")
    assert code == 1 and "goes on where it stopped" in text
    component.error = "COMPONENT_IN_USE"
    code, text = _run("remove")
    assert code == 1 and "Nothing was removed" in text
    component.error = ""
    code, text = _run("remove")
    assert code == 0 and "run this command once more" in text


class Model:
    model, minimum_similarity = "m", 0.5

    def __init__(self, reason: str | None, failure: str | None) -> None:
        self.reason, self.failure = reason, failure

    def unavailable(self) -> str | None:
        return self.reason

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        return [(1.0,) for _ in texts]

    def embed_query(self, text: str) -> tuple[float, ...]:
        if self.failure:
            raise ToolError(self.failure)
        return (float(len(text)),)


def test_a_search_goes_on_by_keyword_when_the_model_fails() -> None:
    assert indexing.query_vector(Model(None, None), "abc") == ((3.0,), None)
    assert indexing.query_vector(Model("ENGINE_NOT_INSTALLED", None), "abc") == (None, "ENGINE_NOT_INSTALLED")
    assert indexing.query_vector(Model(None, "LOCAL_MODEL_MEMORY_LOW"), "abc") == (None, "LOCAL_MODEL_MEMORY_LOW")
