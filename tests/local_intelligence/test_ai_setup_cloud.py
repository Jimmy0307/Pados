# SPDX-License-Identifier: AGPL-3.0-only
"""``pados ai setup`` for a cloud model. The service is played in this process; nothing leaves the computer."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_ai_setup import HOUSE, PROJECTS, Type, granted, keys, run  # noqa: F401

from pados.cli.ai_setup import grants, projects
from pados.cli import provider_key
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.gateway import GatewayBackend
from pados.config import Settings
from pados.enterprise import key_store
from pados.enterprise.classification import DataClassification
from pados.enterprise.os_key_store import SecretService
from pados.providers.setup import ProvidersSetupStore
from pados.runtime_plane.plan import ModelPlanner
from tests.enterprise.test_key_store import Desktop

SYNTHETIC = "synthetic-key-one"
OPEN = "425f8168-efec-4818-99ac-b00a03d6accd"
OURS = (PROJECTS[0], projects.Project(OPEN, "部落格", DataClassification.PUBLIC))
MODELS = ["acme/large", "zeta/small:free", "acme/tiny:free"]
Service = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Every request that would leave the computer."""
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.headers.get("authorization") != f"Bearer {SYNTHETIC}":
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        return httpx.Response(200, json={"data": [{"id": name} for name in MODELS]})

    monkeypatch.setattr(GatewayBackend, "_default_client", lambda _self, timeout: httpx.Client(transport=httpx.MockTransport(answer)))
    return requests


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seen: list[httpx.Request]) -> Settings:
    monkeypatch.setenv("PADOS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OPENROUTER_API_KEY", SYNTHETIC)
    monkeypatch.setattr(projects, "load_projects", lambda _settings: OURS)
    local = tmp_path / "local"
    return Settings(_env_file=None, PADOS_MODEL_CATALOG=str(local / "catalog.json"), PADOS_COMPUTE_NODES_CONFIG=str(local / "nodes.json"),
                    PADOS_PROVIDERS_SETUP=str(local / "providers.json"))


def usable(settings: Settings, project_id: str, level: DataClassification) -> list[str]:
    return [row["model"] for row in ModelPlanner(settings).options(project_id=project_id, classification=level) if row["usable"]]


def test_a_free_model_is_allowed_for_public_projects_after_one_yes(settings: Settings, keys: Type, seen: list[httpx.Request],  # noqa: F811
                                                                   capsys: pytest.CaptureFixture[str]) -> None:
    left = keys("2", "1", "1", "2", "1", "yes")
    assert run(settings) == 0 and left == []
    said = capsys.readouterr().out
    assert said.index("acme/tiny:free [免費]") < said.index("zeta/small:free [免費]") < said.index("3. acme/large\n")
    assert "會離開這台電腦的內容：問題、對話、為問題選用的文件內容" in said and "https://openrouter.ai/api/v1" in said
    assert SYNTHETIC not in said and SYNTHETIC not in Path(settings.providers_setup_path).read_text(encoding="utf-8")
    assert [(item.method, item.url.path) for item in seen] == [("GET", "/api/v1/models")]
    (node,) = load_registry(registry_path(settings)).nodes
    assert node.project_ids == (OPEN,) and node.max_classification is DataClassification.PUBLIC
    assert usable(settings, OPEN, DataClassification.PUBLIC) == ["acme/tiny:free"]
    assert usable(settings, OPEN, DataClassification.INTERNAL) == [] == usable(settings, HOUSE, DataClassification.PUBLIC)


def test_an_internal_project_needs_the_level_that_the_person_chooses(settings: Settings, keys: Type,  # noqa: F811
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    left = keys("2", "1", "1", "1", "1")  # PUBLIC: nothing can be allowed, so nothing is asked
    assert run(settings) == 0 and left == []
    assert "這次不包含 家裡：資料等級高於「公開」" in capsys.readouterr().out
    keys("2", "1", "1", "1", "2", "yes")
    run(settings)
    assert usable(settings, HOUSE, DataClassification.INTERNAL) == ["acme/tiny:free"]


@pytest.mark.parametrize("answers", [("2", ""), ("2", "1", "0"), ("2", "1", "1", ""), ("2", "1", "1", "1", "0"),
                                     ("2", "1", "1", "1", "2", ""), ("2", "1", "1", "1", "2", "y")])
def test_leaving_at_any_step_writes_nothing(settings: Settings, keys: Type, answers: tuple[str, ...]) -> None:  # noqa: F811
    left = keys(*answers)
    assert run(settings) == 0 and left == []
    assert not Path(settings.providers_setup_path).parent.exists() or list(Path(settings.providers_setup_path).parent.glob("*.json")) == []


def test_a_second_run_uses_the_same_connection_and_adds_only_what_is_new(settings: Settings, keys: Type,  # noqa: F811
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    keys("2", "1", "1", "2", "2", "yes")
    run(settings)
    capsys.readouterr()
    keys("2", "1", "1", "2")
    assert run(settings) == 0
    said = capsys.readouterr().out
    assert "OpenRouter（已設定）" in said and "有免費模型" not in said and "部落格（公開、已允許）" in said and "不需要再次允許" in said
    left = keys("2", "1", "2", "1 2", "yes")  # another model, both projects
    assert run(settings) == 0 and left == []
    (entry,) = ProvidersSetupStore(settings.providers_setup_path).load().providers
    assert entry.enabled and set(entry.project_ids) == {HOUSE, OPEN}
    assert sorted(granted(settings), key=len) == [(OPEN,), (HOUSE, OPEN)]


def test_a_stop_between_the_writes_leaves_the_connection_off(settings: Settings, keys: Type,  # noqa: F811
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_: object, **__: object) -> None:
        raise OSError("the disk is full")

    with monkeypatch.context() as patch:
        patch.setattr(grants, "grant_gateway", full)
        keys("2", "1", "1", "2", "1", "yes")
        assert run(settings) == 1
    (entry,) = ProvidersSetupStore(settings.providers_setup_path).load().providers
    assert not entry.enabled and not registry_path(settings).exists()
    keys("2", "1", "1", "2", "yes")
    assert run(settings) == 0 and usable(settings, OPEN, DataClassification.PUBLIC) == ["acme/tiny:free"]


def test_a_missing_key_is_typed_hidden_into_the_key_store(settings: Settings, keys: Type, tmp_path: Path,  # noqa: F811
                                                          monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY")
    desktop = Desktop()
    store = SecretService("test", tmp_path / "key-names.json", "secret-tool", desktop.run)
    monkeypatch.setattr(key_store, "_backend", lambda *_a, **_k: store)
    keys("2", "1", "")
    assert run(settings) == 0 and desktop.items == [] and "沒有金鑰就不能使用" in capsys.readouterr().out
    typed = iter([SYNTHETIC, SYNTHETIC])
    monkeypatch.setattr(provider_key, "_hidden", lambda _prompt: next(typed))
    keys("2", "1", "yes", "1", "2", "1", "yes")
    assert run(settings) == 0 and usable(settings, OPEN, DataClassification.PUBLIC) == ["acme/tiny:free"]
    said = capsys.readouterr().out
    assert "金鑰已存進作業系統的金鑰庫" in said and SYNTHETIC not in said


def test_a_refused_key_and_a_wrong_address_are_explained_and_write_nothing(settings: Settings, keys: Type,  # noqa: F811
                                                                           monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                                                           seen: list[httpx.Request]) -> None:
    keys("2", "2", "http://api.example.com/v1")
    assert run(settings) == 1 and "https:// 開頭" in capsys.readouterr().out
    pasted = "sk-" + "typed-by-mistake"
    keys("2", "2", "https://api.example.com/v1", pasted)
    assert run(settings) == 1
    said = capsys.readouterr().out
    assert "這不是金鑰的名稱" in said and pasted not in said and seen == []
    monkeypatch.setenv("ACME_API_KEY", "synthetic-key-two")
    keys("2", "2", "https://api.example.com/v1", "ACME_API_KEY", "yes")
    assert run(settings) == 1 and "服務不接受這把金鑰" in capsys.readouterr().out
    assert not Path(settings.providers_setup_path).exists()


def test_another_service_gets_its_name_from_its_address(settings: Settings, keys: Type, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setenv("ACME_API_KEY", SYNTHETIC)
    keys("2", "2", "https://api.example.com/v1", "ACME_API_KEY", "yes", "large", "1", "2", "1", "yes")
    assert run(settings) == 0
    (entry,) = ProvidersSetupStore(settings.providers_setup_path).load().providers
    assert (entry.provider_id, entry.enabled) == ("example.com", True)
    assert usable(settings, OPEN, DataClassification.PUBLIC) == ["acme/large"]


def test_what_was_changed_meanwhile_is_not_overwritten(settings: Settings, keys: Type, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    keys("2", "1", "1", "2", "2", "yes")
    run(settings)
    store = ProvidersSetupStore(settings.providers_setup_path)
    (entry,) = store.load().providers

    def changed(_settings: Any) -> tuple[projects.Project, ...]:
        store.update(store.load().revision, lambda setup: setup.model_copy(update={"providers": (entry.model_copy(update={"enabled": False}),)}))
        return OURS

    monkeypatch.setattr(projects, "load_projects", changed)
    keys("2", "1", "1", "1", "yes")
    assert run(settings) == 1 and "另一個視窗" in capsys.readouterr().out
    assert not store.load().providers[0].enabled and granted(settings) == [(OPEN,)]
