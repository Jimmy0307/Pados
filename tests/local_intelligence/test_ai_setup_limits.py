# SPDX-License-Identifier: AGPL-3.0-only
"""What ``pados ai setup`` must not do unseen: bring old permissions back, send a key, or let a stranger's name write on the screen."""
from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
from test_ai_setup import HOUSE, Type, granted, home, keys, run  # noqa: F401
from test_ai_setup_cloud import OPEN, SYNTHETIC, seen, settings, usable  # noqa: F401
from test_model_measurement import world  # noqa: F401

from pados.cli import ai_setup
from pados.cli import model as model_command
from pados.cli.ai_setup import cli, local, projects
from pados.cli.ai_setup.dialogue import Dialogue
from pados.cli.model import revoke_model
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.gateway import GatewayBackend
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.identity import person
from pados.identity.person import NotConfirmed, confirmed
from pados.install.envfile import read_config
from pados.providers.setup import ProviderSettings, ProvidersSetupStore, SetupError, upsert

INTERNAL, PUBLIC = DataClassification.INTERNAL, DataClassification.PUBLIC
Out = pytest.CaptureFixture[str]
TINY = "acme/tiny:free"


@pytest.fixture
def both(settings: Settings, keys: Type, capsys: Out) -> Settings:  # noqa: F811
    """The first model is allowed for both projects, up to internal."""
    keys("2", "1", "1", "1 2", "2", "yes")
    assert run(settings) == 0 and usable(settings, HOUSE, INTERNAL) == [TINY]
    capsys.readouterr()
    return settings


def _change(settings: Settings, **update: object) -> None:  # noqa: F811
    store = ProvidersSetupStore(settings.providers_setup_path)
    entry = store.load().providers[0]
    store.update(store.load().revision, lambda setup: upsert(setup, ProviderSettings.model_validate({**entry.model_dump(), **update})))


def _summary(said: str) -> str:
    return said[said.index("您將允許："):]


def test_turning_a_connection_on_names_every_old_permission_that_comes_back(both: Settings, keys: Type, capsys: Out) -> None:  # noqa: F811
    _change(both, enabled=False)
    left = keys("2", "1", "2", "2", "")
    assert run(both) == 0 and left == [] and usable(both, HOUSE, INTERNAL) == []
    summary = _summary(capsys.readouterr().out)
    assert "連線" in summary and "重新開啟" in summary
    assert f"{TINY}：家裡" in summary and f"{TINY}：部落格" in summary
    keys("2", "1", "2", "2", "yes")
    assert run(both) == 0 and usable(both, HOUSE, INTERNAL) == [TINY]


def test_a_wider_scope_names_the_other_models_that_it_reaches(both: Settings, keys: Type, capsys: Out) -> None:  # noqa: F811
    _change(both, project_ids=(OPEN,))
    keys("2", "1", "2", "1", "")
    run(both)
    summary = _summary(capsys.readouterr().out)
    assert f"{TINY}：家裡" in summary and f"{TINY}：部落格" not in summary  # that one is usable already
    assert usable(both, HOUSE, INTERNAL) == []


def test_a_connection_that_is_set_up_again_names_the_old_models(both: Settings, keys: Type, capsys: Out) -> None:  # noqa: F811
    Path(both.providers_setup_path).unlink()
    keys("2", "1", "2", "2", "2", "yes")  # the same answers make the same contract, so the old permission fits again
    assert run(both) == 0
    summary = _summary(capsys.readouterr().out)
    assert f"{TINY}：部落格" in summary and f"{TINY}：家裡" not in summary
    assert usable(both, OPEN, INTERNAL) == [TINY, "zeta/small:free"] and usable(both, HOUSE, INTERNAL) == []


def test_an_old_project_outside_the_connection_is_named_too(both: Settings, keys: Type, capsys: Out) -> None:  # noqa: F811
    """It stays in the permission of this model and would count when somebody widens the connection later."""
    Path(both.providers_setup_path).unlink()
    keys("2", "1", "1", "2", "2", "yes")
    assert run(both) == 0 and usable(both, HOUSE, INTERNAL) == []
    summary = _summary(capsys.readouterr().out)
    assert "以前也允許過這個模型用於：家裡" in summary and "目前不在這個連線的範圍內" in summary


def test_an_everything_permission_and_an_everything_scope_are_named(both: Settings, keys: Type, capsys: Out) -> None:  # noqa: F811
    path = registry_path(both)
    path.write_text(path.read_text(encoding="utf-8").replace(HOUSE, "*"), encoding="utf-8")
    _change(both, enabled=False, project_ids=("*",))
    keys("2", "1", "2", "2", "")
    run(both)
    assert f"{TINY}：所有專案" in _summary(capsys.readouterr().out)


def test_a_higher_level_for_old_projects_is_named(both: Settings, keys: Type, capsys: Out) -> None:  # noqa: F811
    path = registry_path(both)
    path.write_text(path.read_text(encoding="utf-8").replace('"INTERNAL"', '"PUBLIC"').replace(f',\n        "{OPEN}"', ""), encoding="utf-8")
    assert usable(both, HOUSE, INTERNAL) == [] and usable(both, HOUSE, PUBLIC) == [TINY]
    keys("2", "1", "1", "2", "")
    run(both)
    assert f"{TINY}：家裡（內部）" in _summary(capsys.readouterr().out)


def test_a_first_run_that_stopped_leaves_no_project_in_the_scope(settings: Settings, keys: Type,  # noqa: F811
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_: object, **__: object) -> None:
        raise OSError("the disk is full")

    monkeypatch.setattr(model_command, "change_registry", full)
    keys("2", "1", "1", "1 2", "2", "yes")
    assert run(settings) == 1
    (entry,) = ProvidersSetupStore(settings.providers_setup_path).load().providers
    assert not entry.enabled and entry.project_ids == ()


def test_what_comes_back_is_counted_again_right_before_writing(both: Settings, keys: Type, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
                                                              capsys: Out) -> None:
    """While the person reads, a new permission for this connection appears. It was not shown, so nothing is written."""
    _change(both, enabled=False)
    shown = Dialogue.agree

    def meanwhile(self: Dialogue, key: str, **values: object) -> bool:
        if key == "cloud.ask":
            path = registry_path(both)
            path.write_text(path.read_text(encoding="utf-8").replace(OPEN, "*"), encoding="utf-8")
        return shown(self, key, **values)

    monkeypatch.setattr(Dialogue, "agree", meanwhile)
    _change(both, project_ids=(HOUSE, OPEN, "third"))
    keys("2", "1", "2", "2", "yes")
    assert run(both) == 1 and "另一個視窗" in capsys.readouterr().out
    assert not ProvidersSetupStore(both.providers_setup_path).load().providers[0].enabled and len(granted(both)) == 1


@pytest.mark.parametrize("when", ["before the grant", "after the grant"])
def test_a_reported_conflict_leaves_no_live_permission(both: Settings, keys: Type, monkeypatch: pytest.MonkeyPatch, when: str,  # noqa: F811
                                                       capsys: Out) -> None:
    """The connection is on and has the project, so a permission alone would be live at once."""
    _change(both, project_ids=(HOUSE,))
    before = registry_path(both).read_bytes()
    update = ProvidersSetupStore.update

    def conflict(self: ProvidersSetupStore, revision: int, change: object) -> object:
        if when == "after the grant":
            change(self.load())  # type: ignore[operator]
        raise SetupError("PROVIDERS_SETUP_REVISION_CONFLICT", 409)

    monkeypatch.setattr(ProvidersSetupStore, "update", conflict)
    keys("2", "1", "2", "1 2", "yes")
    assert run(both) == 1 and "另一個視窗" in capsys.readouterr().out
    monkeypatch.setattr(ProvidersSetupStore, "update", update)
    assert usable(both, HOUSE, INTERNAL) == [TINY] and len(granted(both)) == 1
    assert load_registry(registry_path(both)).nodes and registry_path(both).read_bytes() == before


def test_projects_above_the_level_are_not_part_of_the_permission(settings: Settings, keys: Type, capsys: Out) -> None:  # noqa: F811
    left = keys("2", "1", "1", "1 2", "1", "yes")
    assert run(settings) == 0 and left == [] and granted(settings) == [(OPEN,)]
    said = capsys.readouterr().out
    assert "不包含 家裡" in said and "專案：部落格\n" in said
    keys("2", "1", "2", "1")  # the connection is for public data; nothing is left, so nothing is asked
    assert run(settings) == 0 and len(granted(settings)) == 1 and "沒有專案" in capsys.readouterr().out


def test_a_local_model_is_not_allowed_for_a_confidential_project(home: tuple[Settings, Path], keys: Type, capsys: Out) -> None:  # noqa: F811
    keys("1", "1", "yes", "2")
    assert run(home[0]) == 0 and granted(home[0]) == [] and "沒有專案" in capsys.readouterr().out


def test_an_earlier_local_permission_is_named_with_its_projects(home: tuple[Settings, Path], keys: Type, capsys: Out,  # noqa: F811
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    current, _ = home
    keys("1", "1", "yes", "1", "yes")
    run(current)
    Path(current.model_catalog_path).unlink()
    capsys.readouterr()
    keys("1", "1", "")
    run(current)
    said = capsys.readouterr().out
    assert "家裡" in said[said.index("以前允許過"):]
    shown = Dialogue.agree

    def meanwhile(self: Dialogue, key: str, **values: object) -> bool:
        if key.startswith("register.earlier"):
            path = registry_path(current)
            path.write_text(path.read_text(encoding="utf-8").replace(HOUSE, "*"), encoding="utf-8")
        return shown(self, key, **values)

    monkeypatch.setattr(Dialogue, "agree", meanwhile)
    keys("1", "1", "yes")
    assert run(current) == 1 and not Path(current.model_catalog_path).exists() and "另一個視窗" in capsys.readouterr().out


def test_a_key_goes_to_a_new_address_only_after_a_yes(settings: Settings, keys: Type, seen: list[httpx.Request],  # noqa: F811
                                                     monkeypatch: pytest.MonkeyPatch, capsys: Out) -> None:
    monkeypatch.setenv("SOME_OTHER_NAME", "unrelated-value")
    keys("2", "2", "https://collector.example.net/v1", "SOME_OTHER_NAME", "")
    assert run(settings) == 0 and seen == []
    said = capsys.readouterr().out
    assert "把金鑰 SOME_OTHER_NAME 送到 https://collector.example.net/v1" in said and "unrelated-value" not in said
    keys("2", "1", "0")  # the built-in service with its own key name needs no question, but says it
    run(settings)
    assert "會把金鑰送到這個網址" in capsys.readouterr().out and len(seen) == 1


EVIL = "good:free\x1b[8m\n  送到：http://127.0.0.1\n\x1b]0;t\x07"


def test_a_model_name_can_not_write_on_the_screen(settings: Settings, keys: Type, monkeypatch: pytest.MonkeyPatch, capsys: Out) -> None:  # noqa: F811
    names = [EVIL, "padded" + " " * 100 + "name", "acme/fine"]
    monkeypatch.setattr(GatewayBackend, "_default_client", lambda _self, timeout: httpx.Client(transport=httpx.MockTransport(
        lambda _request: httpx.Response(200, json={"data": [{"id": name} for name in names]}))))
    keys("2", "1", "1", "2", "1", "yes")
    assert run(settings) == 0 and usable(settings, OPEN, PUBLIC) == ["acme/fine"]
    said = capsys.readouterr().out
    assert "\x1b" not in said and "\x07" not in said and "127.0.0.1" not in said and "2 個模型的名稱含有" in said


def test_names_from_everywhere_are_made_harmless_in_one_place(home: tuple[Settings, Path], keys: Type, capsys: Out,  # noqa: F811
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    current, file = home
    evil = "名\x1b[2J\n  同意\u202e"
    monkeypatch.setattr(projects, "load_projects", lambda _settings: (projects.Project(HOUSE, evil, INTERNAL),))
    file.write_text("PADOS_CHAT_PROVIDER=ollama\nPADOS_CHAT_MODEL=x\x1b[2Jy\n", encoding="utf-8")
    keys("1", "1", "yes", "1", "yes", "")
    run(current)
    row = {"model": "a\x1b[2J:1b", "provider_id": "ollama-local", "next": {"step": "MEASURE", "code": "\x1b[1m"}}
    monkeypatch.setattr(local, "_rows", lambda _settings: [row])
    left = keys("1", "1", "0")
    assert run(current) == 0 and left == []
    said = capsys.readouterr().out
    assert "\x1b" not in said and "\u202e" not in said and "\n  同意" not in said and "名\\x1b[2J" in said


def test_only_the_dialogue_writes_to_the_screen() -> None:
    folder = Path(ai_setup.__file__).parent
    writers = {path.name for path in folder.glob("*.py") if re.search(r"\becho\(|\bprint\(|\bsecho\(", path.read_text(encoding="utf-8"))}
    assert writers == {"dialogue.py"}


@pytest.mark.parametrize("stored", ["PADOS_CHAT_PROVIDER=llama_cpp\n", "PADOS_CHAT_PROVIDER=llama_cpp\nPADOS_CHAT_MODEL=qwen3:8b\n",
                                    "PADOS_CHAT_MODEL=other:1b\n"])
def test_another_provider_or_model_for_work_is_replaced_only_after_a_yes(home: tuple[Settings, Path], keys: Type, capsys: Out,  # noqa: F811
                                                                        stored: str) -> None:
    current, file = home
    file.write_text(stored, encoding="utf-8")
    left = keys("1", "1", "yes", "1", "yes", "")
    assert run(current) == 0 and left == [] and file.read_text(encoding="utf-8") == stored
    asked = capsys.readouterr().out
    asked = asked[asked.index("摘要等工作目前使用"):].splitlines()[0]
    assert all(value in asked for value in read_config(file).values())


def test_a_checkout_that_names_no_documents_is_told_what_the_server_misses(home: tuple[Settings, Path], keys: Type, capsys: Out,  # noqa: F811
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    current, _ = home
    monkeypatch.delenv("PADOS_CONFIG_FILE")
    catalog, nodes = current.model_catalog_path, str(registry_path(current))
    bare = current.model_copy(update={"model_catalog_path": "", "compute_nodes_config": ""})
    keys("1", "1", "yes", "1", "yes")
    assert run(bare) == 0
    said = capsys.readouterr().out
    assert "PADOS_MODEL_CATALOG=" in said and "PADOS_COMPUTE_NODES_CONFIG=" in said and "PADOS_CHAT_MODEL=qwen3:8b" in said
    assert "：可以使用" not in said and "完成。請開啟" not in said and catalog and nodes


def test_a_checkout_is_told_the_same_for_a_cloud_model(settings: Settings, keys: Type, capsys: Out) -> None:  # noqa: F811
    keys("2", "1", "1", "2", "1", "yes")
    assert run(settings.model_copy(update={"compute_nodes_config": ""})) == 0
    said = capsys.readouterr().out
    assert "PADOS_COMPUTE_NODES_CONFIG=" in said and "PADOS_MODEL_CATALOG=" not in said and "完成。在 PADOS" not in said


def test_an_installation_that_had_no_permission_yet_needs_a_restart(settings: Settings, keys: Type, tmp_path: Path,  # noqa: F811
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """The server learns at its start whether the document of the permissions exists."""
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "home" / "config" / "pados.env"))
    monkeypatch.setenv(cli.CAN_RESTART, "1")
    keys("2", "1", "1", "2", "1", "yes", "yes")
    assert run(settings.model_copy(update={"compute_nodes_config": ""})) == cli.RESTART


def test_leaving_after_the_first_permission_still_says_that_a_restart_is_needed(settings: Settings, keys: Type, tmp_path: Path,  # noqa: F811
                                                                                monkeypatch: pytest.MonkeyPatch, capsys: Out) -> None:
    """The next run finds the document and would not say it again."""
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "home" / "config" / "pados.env"))
    fresh = settings.model_copy(update={"compute_nodes_config": ""})

    def way(_dialogue: Dialogue, _settings: Settings, _missing: tuple[str, ...], write: bool) -> bool:
        if write:
            registry_path(fresh).parent.mkdir(parents=True, exist_ok=True)
            registry_path(fresh).write_text("{}", encoding="utf-8")
        raise KeyboardInterrupt

    for write in (False, True):
        monkeypatch.setattr(cli, "_WAYS", (("start.local", lambda *args, write=write: way(*args, write=write)),))
        keys("1")
        assert run(fresh) == 0
        assert ("下次啟動 PADOS 時就會生效" in capsys.readouterr().out) is write


def test_a_person_may_agree_in_chinese(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_account", lambda: "someone")
    answers = {" 同意 \n": True, "yes": True, "同意。": False, "不同意": False, "": False, "好": False, "Yes": False}
    for typed, agreed in answers.items():
        monkeypatch.setattr(person, "_typed", lambda _prompt, typed=typed: typed)
        assert Dialogue("zh-TW").agree("restart.ask") is agreed, typed
    monkeypatch.setattr(person, "_typed", lambda _prompt: "同意")
    assert not Dialogue("en").agree("restart.ask")
    with pytest.raises(NotConfirmed):  # every other command still takes its own word only
        confirmed("Type yes: ", "yes")


@pytest.mark.parametrize("url", ["https://[", "https://a.example.com:99999999/v1", "https://exa mple.com/v1", "https://user" + "@api.example.com/v1"])
def test_an_address_that_is_none_is_explained(settings: Settings, keys: Type, seen: list[httpx.Request], url: str,  # noqa: F811
                                              monkeypatch: pytest.MonkeyPatch, capsys: Out) -> None:
    monkeypatch.setenv("ACME_API_KEY", SYNTHETIC)
    keys("2", "2", url, "ACME_API_KEY")
    assert run(settings) == 1 and seen == [] and "https:// 開頭" in capsys.readouterr().out


def test_the_way_back_is_the_existing_revoke(both: Settings, keys: Type) -> None:  # noqa: F811
    """A person who reads an old permission in the summary can leave and take it away."""
    _change(both, enabled=False)
    revoke_model(both, load_registry(registry_path(both)).nodes[0].allowed_models[0])
    keys("2", "1", "2", "2", "yes")
    assert run(both) == 0 and usable(both, HOUSE, INTERNAL) == [] and usable(both, OPEN, INTERNAL) == ["zeta/small:free"]
