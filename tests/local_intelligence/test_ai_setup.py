# SPDX-License-Identifier: AGPL-3.0-only
"""``pados ai setup`` for a model of this computer: from a model that Ollama has to one that chat and work may use."""
from __future__ import annotations

import inspect
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from test_model_measurement import world  # noqa: F401
from typer.testing import CliRunner

from pados.cli.ai_setup import cli, dialogue, local, projects
from pados.cli.ai_setup.dialogue import Dialogue, LeftSetup, numbers_in
from pados.cli.ai_setup.texts import TEXTS
from pados.cli import model_measure
from pados.compute_node.device_registry import load_registry, registry_path
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.identity import person
from pados.install.envfile import read_config
from pados.model_measurements import ollama_store
from pados.providers.execution_binding import ExecutionIntent
from pados.providers.factory import ProviderNotConfiguredError, build_chat_provider
from pados.runtime_plane.models import measurements_dir, reports

TRIP = "525f8168-efec-4818-99ac-b00a03d6accd"
HOUSE, OFFICE = "325f8168-efec-4818-99ac-b00a03d6accd", "425f8168-efec-4818-99ac-b00a03d6accd"
PROJECTS = (projects.Project(HOUSE, "家裡", DataClassification.INTERNAL), projects.Project(OFFICE, "公司", DataClassification.CONFIDENTIAL),
            projects.Project(TRIP, "旅行", DataClassification.INTERNAL))
Type = Callable[..., list[str]]


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> Type:
    """What the person types, line by line. Every line must be asked for."""
    left: list[str] = []
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_account", lambda: "someone")
    monkeypatch.setattr(person, "_typed", lambda _prompt: left.pop(0))

    def typed(*lines: str) -> list[str]:
        left[:] = lines
        return left

    return typed


@pytest.fixture
def home(world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Settings, Path]:  # noqa: F811
    """An installation: its configuration file, Ollama with one model, and two projects."""
    settings, _, models = world
    file = tmp_path / "home" / "config" / "pados.env"
    file.parent.mkdir(parents=True)
    file.write_text("# mine\nPADOS_API_PORT=8088\n", encoding="utf-8")
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(file))
    monkeypatch.setenv("OLLAMA_MODELS", str(models))
    monkeypatch.setattr(ollama_store, "running_folders", lambda: iter(()))
    monkeypatch.setattr(projects, "load_projects", lambda _settings: PROJECTS)
    monkeypatch.delenv(cli.CAN_RESTART, raising=False)
    return settings, file


def run(settings: Settings, language: dialogue.Language = "zh-TW") -> int:
    return cli.run(Dialogue(language), settings)


def granted(settings: Settings) -> list[tuple[str, ...]]:
    return [item.project_ids for item in load_registry(registry_path(settings)).nodes if item.authorized]


def test_numbers_and_three_times_yes_make_a_model_usable_for_chat_and_work(home: Any, keys: Type, capsys: pytest.CaptureFixture[str],
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    settings, file = home
    monkeypatch.setenv(cli.CAN_RESTART, "1")
    left = keys("1", "1", "yes", "1", "yes", "yes")
    assert run(settings) == cli.RESTART and left == []
    said = capsys.readouterr().out
    assert "qwen3:8b - 還沒有量測" in said and "第 1 步，共 8 步" in said and "已允許「qwen3:8b」用於：家裡" in said
    assert "只在這台電腦上" in said and "資料等級：最高到「內部」" in said
    assert "AI 對話：可以使用" in said and "摘要等工作：可以使用" in said
    for hidden in (HOUSE, "sha256", "mcp-", str(measurements_dir(settings))):
        assert hidden not in said
    assert granted(settings) == [(HOUSE,)]
    assert read_config(file) == {"PADOS_API_PORT": "8088", "PADOS_CHAT_PROVIDER": "ollama", "PADOS_CHAT_MODEL": "qwen3:8b"}


def test_work_kinds_need_the_two_settings_that_the_setup_writes(home: Any, keys: Type) -> None:
    settings, file = home
    keys("1", "1", "yes", "1", "yes")
    assert run(settings) == 0
    with pytest.raises(ProviderNotConfiguredError):  # what a step shows as LOCAL_MODEL_NOT_READY
        build_chat_provider(settings, intent=ExecutionIntent.STRUCTURED_OUTPUT, project_id=HOUSE)
    stored = read_config(file)
    now = settings.model_copy(update={"chat_provider": stored["PADOS_CHAT_PROVIDER"], "chat_model": stored["PADOS_CHAT_MODEL"]})
    assert build_chat_provider(now, intent=ExecutionIntent.STRUCTURED_OUTPUT, project_id=HOUSE) is not None


def test_a_second_run_asks_only_what_is_new(home: Any, keys: Type, capsys: pytest.CaptureFixture[str]) -> None:
    settings, _ = home
    keys("1", "1", "yes", "1", "yes")
    run(settings)
    capsys.readouterr()
    left = keys("1", "1", "1")
    assert run(settings) == 0 and left == []
    said = capsys.readouterr().out
    assert "qwen3:8b - 已允許使用" in said and "家裡（內部、已允許）" in said and "不需要再次允許" in said
    assert len(reports(settings)) == 1 and granted(settings) == [(HOUSE,)]
    left = keys("1", "1", "1 2 3", "yes")
    assert run(settings) == 0 and left == [] and granted(settings) == [(HOUSE, TRIP)]
    assert "「公司」" not in said and "這次不包含 公司：資料等級高於" in capsys.readouterr().out


@pytest.mark.parametrize("answers", [("1", "1", "yes", "1", ""), ("1", "1", "yes", "1", "y"), ("1", "1", "yes", "1", "YES please"),
                                     ("1", "1", "yes", ""), ("1", "1", "yes", "0")])
def test_only_the_whole_word_allows_and_the_next_run_goes_on_from_there(home: Any, keys: Type, answers: tuple[str, ...]) -> None:
    settings, file = home
    before = file.read_bytes()
    left = keys(*answers)
    assert run(settings) == 0 and left == []
    assert granted(settings) == [] and file.read_bytes() == before
    left = keys("1", "1", "1", "yes")  # measured and registered already
    assert run(settings) == 0 and left == [] and granted(settings) == [(HOUSE,)]


@pytest.mark.parametrize("answers", [("",), ("0",), ("1", ""), ("1", "1", ""), ("9", "x", "１ ２", "7", "8")])
def test_leaving_early_changes_nothing(home: Any, keys: Type, answers: tuple[str, ...]) -> None:
    settings, file = home
    before = file.read_bytes()
    keys(*answers)
    assert run(settings) == 0
    assert not measurements_dir(settings).exists() and not registry_path(settings).exists() and file.read_bytes() == before


@pytest.mark.parametrize(("failure", "said"), [(KeyboardInterrupt(), "已離開"), (OSError("D:/private/somebody"), "代碼 OSError")])
def test_a_measurement_that_stops_leaves_no_folder(home: Any, keys: Type, monkeypatch: pytest.MonkeyPatch, failure: BaseException, said: str,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    settings, _ = home

    def stopped(_target: object, out: Path, **_: object) -> None:
        out.mkdir(parents=True)
        (out / "part.json").write_text("{}", encoding="utf-8")
        raise failure

    monkeypatch.setattr(model_measure, "measure", stopped)
    keys("1", "1", "yes")
    run(settings)
    shown = capsys.readouterr().out
    assert said in shown and "somebody" not in shown and list(measurements_dir(settings).iterdir()) == []


def test_without_a_person_at_a_terminal_nothing_is_asked(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, _ = home
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(person, "_typed", lambda _prompt: pytest.fail("a question without a terminal"))
    done = CliRunner().invoke(cli.ai_app, ["setup"], input="1\n1\nyes\n1\nyes\n")
    assert done.exit_code == 1 and "終端機視窗" in done.output and not registry_path(settings).exists()
    assert CliRunner().invoke(cli.ai_app, ["setup", "--yes"]).exit_code == 2
    assert set(inspect.signature(cli.ai_setup).parameters) == {"lang"}


def test_an_earlier_permission_is_named_before_registering_brings_it_back(home: Any, keys: Type, capsys: pytest.CaptureFixture[str]) -> None:
    settings, _ = home
    keys("1", "1", "yes", "1", "yes")
    run(settings)
    Path(settings.model_catalog_path).unlink()
    left = keys("1", "1", "")
    assert run(settings) == 0 and left == [] and not Path(settings.model_catalog_path).exists()
    assert "您以前允許過這個模型用於：家裡" in capsys.readouterr().out


def test_another_work_model_is_replaced_only_after_a_yes(home: Any, keys: Type, capsys: pytest.CaptureFixture[str]) -> None:
    settings, file = home
    file.write_text("PADOS_CHAT_PROVIDER=ollama\nPADOS_CHAT_MODEL=other:1b\n", encoding="utf-8")
    keys("1", "1", "yes", "1", "yes", "")
    run(settings)
    said = capsys.readouterr().out
    assert read_config(file)["PADOS_CHAT_MODEL"] == "other:1b" and said.index("摘要等工作：可以使用") < said.index("目前使用「ollama / other:1b」")
    keys("1", "1", "1", "yes")
    run(settings)
    assert read_config(file)["PADOS_CHAT_MODEL"] == "qwen3:8b"


def test_an_environment_variable_that_wins_is_named(home: Any, keys: Type, monkeypatch: pytest.MonkeyPatch,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    settings, _ = home
    monkeypatch.setenv("PADOS_CHAT_MODEL", "from-windows:1b")
    keys("1", "1", "yes", "1", "yes")
    run(settings)
    assert "環境變數 PADOS_CHAT_MODEL 有另一個值" in capsys.readouterr().out


def test_a_checkout_gets_the_lines_and_no_file_is_changed(home: Any, keys: Type, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    settings, file = home
    before = file.read_bytes()
    monkeypatch.delenv("PADOS_CONFIG_FILE")
    keys("1", "1", "yes", "1", "yes")
    assert run(settings) == 0
    assert "PADOS_CHAT_MODEL=qwen3:8b" in capsys.readouterr().out and file.read_bytes() == before


def test_a_model_that_the_cloud_of_ollama_runs_can_not_be_chosen_here(home: Any, keys: Type, monkeypatch: pytest.MonkeyPatch,
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    settings, _ = home
    row = {"model": "big:480b-cloud", "provider_id": "ollama-local", "next": {"step": "MEASURE", "code": None}}
    monkeypatch.setattr(local, "_rows", lambda _settings: [row])
    keys("1", "1", "0")
    assert run(settings) == 0 and "在雲端執行，不在這台電腦上" in capsys.readouterr().out
    assert [local.runs_in_the_cloud(name) for name in ("a:cloud", "a:1b-cloud", "cloud:1b", "a:1b")] == [True, True, False, False]


def test_an_ollama_that_does_not_run_is_said_with_what_to_do(home: Any, keys: Type, capsys: pytest.CaptureFixture[str]) -> None:
    settings, _ = home
    keys("1")
    assert run(settings.model_copy(update={"ollama_base_url": "http://127.0.0.1:9"}), "en") == 1
    assert "Ollama does not answer. Start it" in capsys.readouterr().out


def test_a_list_is_searched_and_shown_in_parts(keys: Type) -> None:
    names = [f"model-{number}" for number in range(40)]
    for typed, wanted in ((("16", "2"), 16), (("model-39", "1"), 39), (("nothing", "3"), 2), (("99", "1"), 0)):
        left = keys(*typed)
        assert Dialogue("en").find("cloud.model", names) == wanted and left == []
    assert numbers_in("1，3、3", 3) == (0, 2) and numbers_in("4", 3) == () and numbers_in("1 x", 3) == ()
    with pytest.raises(LeftSetup):
        numbers_in("1 0", 3)


def test_every_text_has_both_languages_with_the_same_places() -> None:
    import re

    for key, both in TEXTS.items():
        chinese, english = (set(re.findall(r"\{(\w+)\}", item)) for item in both)
        assert all(both) and chinese == english, key
