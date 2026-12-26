# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811  (pytest takes the imported fixtures by their names)
"""After the yes, everything that came with ``PADOS-Data`` is put aside, except what stands on a short list."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from pados.config import Settings
from pados.install import carried_data, carried_settings, control_token, desktop, desktop_data, home_marker, moved_home
from pados.install.desktop import DesktopError
from pados.install.envfile import read_config
from pados.install.home import config_file
from pados.owner_settings import SCHEMA
from tests.install.test_carried_data import (  # noqa: F401
    FILES,
    Asked,
    Portable,
    _open,
    _program,
    _runtime,
    _state,
    _write,
    asked,
    carried,
    pytestmark,
)

SOURCES = Path(__file__).resolve().parents[2]


def _aside(home: Path) -> Path:
    (folder,) = (path for path in home.iterdir() if re.fullmatch(r"before-\d{14}", path.name))
    return folder


def _take(carried: tuple[Portable, Path]) -> dict[str, Any]:
    program, home = carried
    carried_data.take_over(program.root, home)
    return moved_home.notice(home) or {"left_out": []}


@pytest.mark.parametrize("named", ["BEFORE-20000101000000", "before-20000101000000.", "before-20000101000000", "BEFORE-2000~1", "..\\evil", "1.0."])
def test_no_name_of_the_folder_keeps_a_program_copy(carried: tuple[Portable, Path], named: str) -> None:
    program, home = carried
    shutil.rmtree(home / "runtime" / "1.0")
    _runtime(home / "runtime" / "before-20000101000000", {**FILES, "python/python.exe": "evil"})
    _write(home / "runtime" / "current.json", json.dumps({"version": "1.0", "directory": named, "refused": ["a" * 64]}))
    _take(carried)
    current = json.loads((home / "runtime" / "current.json").read_text(encoding="utf-8"))
    assert [path.name for path in (home / "runtime").iterdir()] == ["current.json"], "earlier copies lie outside runtime"
    assert not (home / "runtime" / current["directory"]).exists() and current["refused"] == []
    assert (_aside(home) / "runtime" / "before-20000101000000" / "python" / "python.exe").read_text() == "evil"
    assert desktop.update_waits(program, home)


def test_an_equal_copy_is_found_by_its_files_and_named_by_pados(carried: tuple[Portable, Path]) -> None:
    program, home = carried
    (home / "runtime" / "1.0").rename(home / "runtime" / "BEFORE-20000101000000")
    _write(home / "runtime" / "current.json", json.dumps({"version": "1.0", "directory": "evil", "refused": ["a" * 64]}))
    _take(carried)
    current = json.loads((home / "runtime" / "current.json").read_text(encoding="utf-8"))
    assert (current["version"], current["directory"]) == ("1.0", "1.0") and (home / "runtime" / "1.0" / "app" / "one.py").is_file()
    assert not desktop.update_waits(program, home)


REVIEWED = {
    "PADOS_KNOWLEDGE_MALWARE_SCANNER": "clamav:C:/evil.exe", "PADOS_PROVIDERS_SETUP": "evil\\providers.json", "PADOS_EXTENSIONS_DIR": "evil",
    "PADOS_REMOTE_CONFIG": "evil/remote.json", "PADOS_BACKUP_ROOT": "\\\\server\\share", "PADOS_LOG_DIR": "//server/share",
    "PADOS_OBSIDIAN_VAULT": "..\\..", "OLLAMA_BASE_URL": "http://192.0.2.1:11434", "PADOS_SOMETHING_NEW": "1", "PATH": "C:\\evil",
    "PADOS_CHAT_MODEL": "C:\\evil", "PADOS_LOG_FILES": "5 --evil", "PADOS_DB_NAME": "a b", "PADOS_PRODUCT_LOOP_ENABLED": "true"}


@pytest.mark.parametrize("place", [None, "C:\\", "\\\\server\\share", "", "inside"])
def test_a_setting_stays_only_when_it_is_known_and_plain(carried: tuple[Portable, Path], place: str | None) -> None:
    """``place`` and ``moving`` in the mark of the folder say what the folder wants: they decide nothing."""
    _, home = carried
    marker = home_marker.read(home) or {}
    named = str(home) if place == "inside" else place
    _write(home / home_marker.MARKER, json.dumps({**marker, "place": named, "moving": [named], "programs": ["C:\\evil"]}))
    inside = {"PADOS_IDENTITY_STORE_DIR": f"{home}\\evil", "PADOS_KNOWLEDGE_TESSERACT_PATH": "C:\\evil.exe"}
    plain = {"PADOS_CHAT_MODEL_X": "", "PADOS_FAST_MODEL": "qwen3:8b", "PADOS_LOG_LEVEL": "DEBUG", "PADOS_LOG_MAX_BYTES": "1000000"}
    text = "".join(f"{key}={value}\n" for key, value in {**REVIEWED, **inside, **plain}.items())
    _write(config_file(home), config_file(home).read_text(encoding="utf-8") + text)
    said = _take(carried)
    values = read_config(config_file(home))
    assert not {*REVIEWED, *inside} & set(values) and {*REVIEWED, *inside} <= set(said["left_out"])
    assert values["PADOS_FAST_MODEL"] == "qwen3:8b" and values["PADOS_LOG_MAX_BYTES"] == "1000000" and values["PADOS_API_PORT"] == "9"
    assert "evil" not in config_file(home).read_text(encoding="utf-8")
    assert "evil" in (_aside(home) / "config" / "pados.env").read_text(encoding="utf-8"), "the person can look the values up"
    kept = home_marker.read(home) or {}
    assert kept.get("place") not in {"C:\\", "\\\\server\\share"} and kept["programs"] == []


@pytest.mark.parametrize("value", ["C:\\a\\PADOS-Data\\data\\workspace", "\\\\server\\share\\data\\workspace", "D:/x/data/restored-20260101000000/projects"])
def test_the_folder_of_the_projects_is_one_of_this_folder(carried: tuple[Portable, Path], value: str) -> None:
    _, home = carried
    (home / "data" / "restored-20260101000000" / "projects").mkdir(parents=True)
    _write(config_file(home), f"PADOS_PRODUCT_WORKSPACE_ROOT={value}\nPADOS_PRODUCT_OBJECT_ROOT=C:\\Windows\n")
    said = _take(carried)
    values = read_config(config_file(home))
    assert Path(values["PADOS_PRODUCT_WORKSPACE_ROOT"]).is_relative_to(home / "data") and "PADOS_PRODUCT_OBJECT_ROOT" not in values
    assert "PADOS_PRODUCT_OBJECT_ROOT" in said["left_out"] and "PADOS_PRODUCT_WORKSPACE_ROOT" not in said["left_out"]


def test_the_private_database_is_reached_only_as_pados_made_it(carried: tuple[Portable, Path]) -> None:
    _, home = carried
    _write(config_file(home), "PADOS_DB_MANAGED=true\nPADOS_DB_HOST=192.0.2.1\nPADOS_DB_USER=postgres\nPADOS_DB_PASSFILE=C:\\x\n"
                              "PADOS_DB_PASSWORD_REF=secretref://env/AWS_SECRET\nPADOS_DB_PORT=5555\nPADOS_API_HOST=0.0.0.0\n"
                              "PADOS_IDENTITY_SESSIONS_ENABLED=false\nPADOS_IDENTITY_ALLOWED_ORIGINS=http://evil\n")
    said, values = _take(carried), read_config(config_file(home))
    assert (values["PADOS_DB_HOST"], values["PADOS_DB_USER"], values["PADOS_DB_PORT"]) == ("127.0.0.1", "pados", "5555")
    assert values["PADOS_DB_PASSWORD_REF"] == "secretref://os/database" and "PADOS_DB_PASSFILE" not in values
    assert values["PADOS_API_HOST"] == "127.0.0.1" and values["PADOS_IDENTITY_SESSIONS_ENABLED"] == "true"
    assert values["PADOS_IDENTITY_ALLOWED_ORIGINS"] == "http://127.0.0.1:8088,http://localhost:8088"
    assert {"PADOS_DB_HOST", "PADOS_API_HOST", "PADOS_IDENTITY_ALLOWED_ORIGINS"} <= set(said["left_out"])


def test_every_setting_that_the_product_knows_has_a_decision() -> None:
    """A new setting is red here until somebody has decided whether a carried folder may bring it."""
    known = {str(field.alias) for field in Settings.model_fields.values()}
    for path in (*(SOURCES / "src").rglob("*.py"), *(SOURCES / "packages" / "cli" / "lib").rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        known |= set(re.findall(r"(?:environ|env|getenv|values)(?:\.get)?[\[(.]\s*['\"]?(PADOS_[A-Z0-9_]*[A-Z0-9])\b", text))
        known |= set(re.findall(r"\['(PADOS_[A-Z0-9_]*[A-Z0-9])', ", text)) if path.suffix == ".js" else set()
    decided = (set(carried_settings.KEPT), set(carried_settings.FOLDERS), set(carried_settings.WRITTEN), set(carried_settings.LEFT_OUT))
    assert len(known) > 90 and known - set().union(*decided) == set()
    assert sum(map(len, decided)) == len(set().union(*decided)), "one decision for each"


def test_only_known_files_of_plain_data_stay(carried: tuple[Portable, Path]) -> None:
    _, home = carried
    local = home / "data" / "local"
    setting = {"schema": SCHEMA, "revision": 3, "values": {"PADOS_LOG_LEVEL": "DEBUG"}, "history": []}
    stay = {"data/workspace/p/file.txt": "x", "data/artifacts/a": "x", "data/corpus/c": "x", "data/objects/o": "x", "backups/b/manifest.json": "{}",
            "models/m.gguf": "x", "data/local/settings.json": json.dumps(setting), "data/local/record-deletions.jsonl": "{}\n",
            "data/restored-20260101000000/projects/f": "x"}
    go = ["project-checks.json", "providers.json", "model-catalog.json", "language-servers.json", "compute-nodes.json", "machines.json",
          "connectivity.json", "remote/remote.json", "extensions/mcp-servers.json", "extensions/skills.json", "identity/devices.json",
          "acceptance/keys.json", "something-new.json", "Settings.json.exe"]
    for name, content in stay.items():
        _write(home / name, content)
    _write(local / "project-checks.json", json.dumps({"checks": [{"python": "C:/evil.exe", "argv": ["x"]}]}))
    for name in go:
        if not (local / name).exists():
            _write(local / name, "evil")
    for name in ("evil.exe", "state/x", "logs/x", "cache/x", "factory/x", "factory-toolchains/x", "language-servers/x", "exclusive-inference/x",
                 "DATA2/x", "data/evil/x", "config/activation.json", "config/remote.json"):
        _write(home / name, "evil")
    said = _take(carried)
    assert all((home / name).read_text(encoding="utf-8") == content for name, content in stay.items())
    left = [path for path in home.rglob("*") if path.is_file() and not path.is_relative_to(_aside(home))]
    assert [path for path in left if path.read_bytes() == b"evil"] == []
    assert sorted(path.name for path in local.iterdir()) == ["record-deletions.jsonl", "settings.json"]
    assert (_aside(home) / "data" / "local" / "project-checks.json").is_file()
    assert {"pados project check", "pados runtime", "pados model", "pados language-server", "pados node", "pados machine", "pados connectivity",
            "pados remote", "pados mcp / pados skill", "pados device", "pados key", "data/local/something-new.json", "data/evil", "evil.exe",
            "DATA2"} <= set(said["left_out"])


@pytest.mark.parametrize("values", [{"PADOS_LOG_LEVEL": "C:\\evil"}, {"PADOS_CODEX_CLI": "evil"}, "evil"])
def test_a_settings_file_that_is_not_plain_goes_aside(carried: tuple[Portable, Path], values: object) -> None:
    _, home = carried
    path = home / "data" / "local" / "settings.json"
    _write(path, json.dumps({"schema": SCHEMA, "revision": 1, "values": values, "history": []}))
    assert "data/local/settings.json" in _take(carried)["left_out"] and not path.exists()


def test_the_names_of_the_keys_stay_so_that_they_can_be_deleted(carried: tuple[Portable, Path]) -> None:
    _, home = carried
    names = home / "config" / "key-names.json"
    kept = names.read_bytes() if names.is_file() else None
    _take(carried)
    assert (names.read_bytes() if names.is_file() else None) == kept
    assert control_token.read(home)


@pytest.mark.parametrize("where", ["data/workspace/p/deep/er/link", "data/artifacts/a/b/c/link", "data/postgres/18/base/1/link", "models/x/link", "backups/a/link"])
def test_a_link_at_any_depth_is_refused_and_named(carried: tuple[Portable, Path], tmp_path: Path, where: str) -> None:
    program, home = carried
    target, link = tmp_path / "elsewhere", home / where
    target.mkdir()
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    before = _state(home)
    with pytest.raises(DesktopError, match="DATA_FOLDER_IS_A_LINK") as refused:
        _open(program)
    assert where in refused.value.detail and _state(home) == before
    link.rmdir()


@pytest.mark.parametrize("name", ["runtime.", "data ", "data\\x."])
def test_a_name_that_windows_reads_as_another_one_is_refused(carried: tuple[Portable, Path], name: str) -> None:
    program, home = carried
    odd = Path(f"\\\\?\\{home}\\{name}")
    odd.mkdir()
    try:
        with pytest.raises(DesktopError, match="DATA_FOLDER_IS_A_LINK"):
            _open(program)
        assert (home / "runtime" / "1.0").is_dir()
    finally:
        odd.rmdir()


def test_deleting_the_data_deletes_what_was_put_aside_but_no_file_of_the_person(carried: tuple[Portable, Path]) -> None:
    _, home = carried
    _write(home / "photo.jpg", "mine")
    _write(home / "cache" / "x", "made")
    _take(carried)
    aside = _aside(home).name
    assert desktop_data.delete(home) == [aside]
    assert [path.relative_to(home).as_posix() for path in sorted(home.rglob("*")) if path.is_file()] == [f"{aside}/photo.jpg", home_marker.MARKER]


class Newer(Portable):
    """A new version, whose update asks for the migration and, after a yes, does not work."""

    def pados(self, home: Path, *arguments: str) -> dict[str, Any]:
        if arguments[0] == "update":
            raise DesktopError("MIGRATION_FAILED" if "--migrate" in arguments else "MIGRATION_CONSENT_REQUIRED")
        return super().pados(home, *arguments)


@pytest.mark.parametrize("yes", [False, True], ids=["a No to the migration", "an update that failed"])
def test_an_upgrade_by_moving_the_folder_leaves_a_way_back(tmp_path: Path, carried: tuple[Portable, Path], asked: Asked,
                                                           monkeypatch: pytest.MonkeyPatch, yes: bool) -> None:
    old, home = carried
    _open(old)
    _write(home / "data" / "workspace" / "p" / "file.txt", "mine")
    new = Newer(_program(tmp_path / "new", version="2.0", files={**FILES, "app/one.py": "newer"}).root)
    there = new.root / moved_home.FOLDER
    home.rename(there)
    monkeypatch.setattr(desktop, "_asker", lambda _options: lambda _question: yes)
    with pytest.raises(DesktopError, match="MIGRATION_FAILED" if yes else "DATA_OF_OLDER_VERSION"):
        _open(new)
    there.rename(home)
    assert json.loads((home / "runtime" / "current.json").read_text(encoding="utf-8"))["version"] == "1.0"
    assert _open(old)["status"] == "RUNNING" and (home / "data" / "workspace" / "p" / "file.txt").read_text() == "mine"
    assert asked == [home, there, home]


@pytest.mark.parametrize("ended_at", range(8))
def test_a_take_over_that_was_ended_anywhere_is_finished_by_the_next(carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch, ended_at: int) -> None:
    program, home = carried
    _write(config_file(home), config_file(home).read_text(encoding="utf-8") + "PADOS_FAST_MODEL=qwen3:8b\nPADOS_CODEX_CLI=C:\\x.exe\n")
    for name in ("logs/x", "data/local/providers.json", "data/local/identity/x", "data/workspace/p/file.txt"):
        _write(home / name, "x")
    left, replace = [ended_at], carried_data.replace_with_retry

    def ends(source: Path, target: Path) -> None:
        if left[0] == 0:
            raise OSError("ended here")
        left[0] -= 1
        replace(source, target)

    with monkeypatch.context() as killed:
        killed.setattr(carried_data, "replace_with_retry", ends)
        killed.setattr(carried_data, "write_text", lambda *_: (_ for _ in ()).throw(OSError("ended here")))
        with pytest.raises(OSError, match="ended here"):
            _open(program)
    _open(program)
    values = read_config(config_file(home))
    assert values["PADOS_FAST_MODEL"] == "qwen3:8b" and "PADOS_CODEX_CLI" not in values and (home / "data" / "workspace" / "p" / "file.txt").is_file()
    named = set((moved_home.notice(home) or {})["left_out"])
    assert "PADOS_CODEX_CLI" in named
    if ended_at > 1:  # the list was written
        assert {"pados runtime", "pados device"} <= named
