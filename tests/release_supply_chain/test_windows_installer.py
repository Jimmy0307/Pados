"""The Windows setup program: pinned parts, no rights beyond the account, and an SBOM of everything inside."""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

from pados.config import OPERATIONAL_REVISION_DEFAULT
from tests.release_supply_chain import windows_program

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "packages" / "installer"
PARTS = ("strays.nsh", "common.nsh", "removal.nsh", "copying.nsh", "pados.nsi")


@pytest.fixture(scope="module")
def builder() -> ModuleType:
    sys.path.insert(0, str(INSTALLER))
    try:
        import build_installer
    finally:
        sys.path.remove(str(INSTALLER))
    return build_installer


def test_every_part_is_pinned_and_none_is_in_git() -> None:
    components = json.loads((INSTALLER / "components.json").read_text(encoding="utf-8"))["components"]
    assert set(components) == {"postgresql", "pgvector", "vcruntime", "node", "nsis"}
    for name, item in components.items():
        assert item["url"].startswith("https://") and re.fullmatch(r"[0-9a-f]{64}", item["sha256"]), name
        assert item["license"] and item["origin"] and item["sha256_origin"], name
    ignored = (ROOT / "packages" / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert {"installer/build/", "installer/cache/"} <= {line.strip() for line in ignored}


def test_a_changed_download_ends_the_build(builder: ModuleType, tmp_path: Path) -> None:
    import components  # loaded by build_installer

    (tmp_path / f"node-{components.pinned()['node']['version']}.zip").write_bytes(b"something else")
    with pytest.raises(SystemExit, match="SHA256_MISMATCH node"):
        components.fetch("node", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_the_setup_stays_inside_the_account_and_its_own_folders(builder: ModuleType) -> None:
    script = "".join((INSTALLER / name).read_text(encoding="utf-8") for name in PARTS)
    assert "RequestExecutionLevel user" in script and "SetShellVarContext current" in script
    assert "HKLM" not in script and "SetShellVarContext all" not in script and "CurrentVersion\\Run" not in script
    assert not re.search(r"(?i)\b(sc|net)\.exe|EnVar|HKCU \"Environment", script)
    assert 'RMDir /r "$INSTDIR"' not in script  # only the folders that the setup made
    uninstall = script.split('Section "Uninstall"')[1]
    assert set(re.findall(r'RMDir /r "\$INSTDIR\\(\w+)"', uninstall)) == set(builder.FOLDERS)
    switch = (INSTALLER / "launcher" / "switch.c").read_text(encoding="utf-8")  # it moves exactly these folders, forth and back
    moved = re.findall(r"folders\[\] = \{(.+)\};", switch)
    assert len(moved) == 1 and tuple(re.findall(r'L"(\w+)"', moved[0])) == builder.FOLDERS
    assert re.findall(r"RemoveDirectory\w*\(.*", switch) == ["RemoveDirectoryW(folder); /* only when it is empty */"]
    assert "FO_DELETE" not in switch
    assert re.findall(r"DeleteFileW\((\w+)\)", switch) == ["old", "path"]  # the second name of a file that stays, and setup.pending
    assert "same_file(old, place)) return DeleteFileW(old)" in switch


def test_a_folder_that_another_account_may_own_is_refused_before_anything_in_it_runs() -> None:
    script = (INSTALLER / "pados.nsi").read_text(encoding="utf-8")
    guard = script.split("Function CheckFolder")[1].split("FunctionEnd")[0]
    assert guard.index("TextNewFolder") < guard.index("install.txt"), "a planted install.txt must not open the way"
    section = script.split('Section "PADOS"')[1]
    order = [section.index(f"Call {name}") for name in ("CheckFolder", "StopRunning", "ProtectFolder")]
    assert order == sorted(order) and order[-1] < section.index("File /r")


def test_every_text_exists_in_both_languages() -> None:
    texts = (INSTALLER / "texts.nsh").read_text(encoding="utf-8-sig")
    found = re.findall(r"^LangString (\w+) \$\{LANG_(ENGLISH|TRADCHINESE)\} \"(.+)\"$", texts, re.MULTILINE)
    english, chinese = ({name for name, language, _ in found if language == wanted} for wanted in ("ENGLISH", "TRADCHINESE"))
    script = "".join((INSTALLER / name).read_text(encoding="utf-8") for name in PARTS)
    assert "pados.cmd" not in "".join(line for line in script.splitlines() if "Exec" in line) and " cli" not in "".join(
        line for line in script.splitlines() if "ExecWait" in line)  # only commands that have a limit of their own (launcher.c)
    used = set(re.findall(r"\$\((Text\w+)\)", script))
    assert english == chinese == used


def test_no_way_out_of_the_setup_is_silent() -> None:
    """A silent run has only its exit code and the log: each Quit and Abort comes after a line of the log, or is no way out."""
    inside = {name: re.findall(r"(?ms)^(?:Function|Section|!macro) (.+?)$(.*?)^(?:FunctionEnd|SectionEnd|!macroend)$",
                               (INSTALLER / name).read_text(encoding="utf-8")) for name in PARTS}
    ways = {}
    for parts in inside.values():
        for name, body in parts:
            lines = [re.sub(r"\s*(;.*)?$", "", line).strip() for line in body.splitlines()]
            for at, line in enumerate(lines):
                if re.match(r"(?i)(quit|abort)\b", line):
                    ways[name] = any(re.fullmatch(r"Call (un\.)?WriteReason", earlier) for earlier in lines[max(0, at - 5):at])
    assert ways == {"Refuse TEXT": True, "StopRunning": True, "un.DataLeave": False, "un.DataPage": False}  # one stays on its page, one skips it
    refuse = dict(inside["common.nsh"])["Refuse TEXT"]  # the window shows what was made before the other functions ran
    assert refuse.count("${TEXT}") == 1 and refuse.index("${TEXT}") < refuse.index("Call") and 'MB_ICONSTOP "$Reason"' in refuse
    outside = "".join((INSTALLER / name).read_text(encoding="utf-8") for name in inside)
    assert len(re.findall(r"(?im)^\s*(?:quit|abort)\b", outside)) == len(ways)
    assert len(re.findall(r"(?m)^\s*SetErrorLevel 2$", outside)) == 2


def test_the_small_programs_name_everything_by_its_full_path(builder: ModuleType) -> None:
    assert builder.SMALL_FILES["Set up AI.cmd"].splitlines()[-1] == "pause"  # the last words stay readable
    assert 'call "%~dp0pados.cmd" ai setup' in builder.SMALL_FILES["Set up AI.cmd"]
    for name, text in builder.SMALL_FILES.items():
        assert text.isascii() and "%~dp0" in text, name
        assert not re.search(r"(?m)^\s*(node|python|cmd)\b", text), name


def test_the_sbom_lists_the_parts_of_the_setup_and_of_the_runtime(builder: ModuleType, tmp_path: Path) -> None:
    inner = {"metadata": {"component": {"bom-ref": "pkg:npm/runtime@1", "name": "runtime", "version": "1", "type": "application"}},
             "components": [{"bom-ref": "pkg:pypi/fastapi@1", "name": "fastapi", "version": "1", "type": "library"}],
             "dependencies": [{"ref": "pkg:npm/runtime@1", "dependsOn": ["pkg:pypi/fastapi@1"]}]}
    (tmp_path / "package").mkdir()
    (tmp_path / "package" / "sbom.cdx.json").write_text(json.dumps(inner), encoding="utf-8")
    first, second = (builder.installer_sbom(tmp_path, "1.0.0", stamp) for stamp in ("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"))
    assert {item["name"] for item in first["components"]} == {*builder.BUNDLED, "runtime", "fastapi"}
    assert "pkg:npm/runtime@1" in first["dependencies"][0]["dependsOn"]
    assert first["serialNumber"] == second["serialNumber"]
    refs = [item["bom-ref"] for item in first["components"]]
    assert len(set(refs)) == len(refs)


def test_the_icon_is_the_same_in_every_build(tmp_path: Path, builder: ModuleType) -> None:
    for name in ("a.ico", "b.ico"):
        builder.write_icon(tmp_path / name)
    data = (tmp_path / "a.ico").read_bytes()
    assert data == (tmp_path / "b.ico").read_bytes() and data[:6] == b"\0\0\1\0\4\0"


def test_windows_version_numbers(builder: ModuleType) -> None:
    assert builder.windows_version("0.1.0-alpha.2") == "0.1.0.2" and builder.windows_version("1.2.3") == "1.2.3.0"
    with pytest.raises(SystemExit):
        builder.windows_version("1.2")


def test_a_released_version_is_not_built_again(builder: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    released = json.loads((ROOT / "packages" / "released-versions.json").read_text(encoding="utf-8"))["versions"][0]
    monkeypatch.setattr(builder, "unpack_package", lambda *_: {"version": released, "name": builder.RUNTIME})
    monkeypatch.setattr(builder.shutil, "copytree", lambda *_: pytest.fail("built"))
    with pytest.raises(SystemExit, match="VERSION_ALREADY_RELEASED"):
        builder.stage_all(tmp_path, tmp_path / "stage")


def test_the_lgpl_texts_are_the_published_ones() -> None:
    import hashlib

    expected = {"LGPL-2.1.txt": "20e50fe7aae3e56378ebf0417d9de904f55a0e61e4df315333e632a4d3555d95",
                "LGPL-3.0.txt": "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118",
                "GPL-3.0.txt": "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903"}
    folder = ROOT / "packages" / "scripts" / "vendor" / "licenses"
    assert {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.iterdir()} == expected


def test_the_acceptance_can_make_an_older_and_a_broken_version_of_this_source(tmp_path: Path) -> None:
    """Both follow the newest migration by themselves, so a new one does not stop the acceptance."""
    variants = windows_program.module("variants")
    app = tmp_path / "app"
    shutil.copytree(ROOT / "migrations", app / "migrations", ignore=shutil.ignore_patterns("__pycache__"))
    (app / "src" / "pados").mkdir(parents=True)
    shutil.copyfile(ROOT / "src" / "pados" / "config.py", app / "src" / "pados" / "config.py")
    head, before, path = variants.last_migration(app)
    assert head == OPERATIONAL_REVISION_DEFAULT and path.is_file()
    variants._older(app)
    assert variants.last_migration(app)[0] == before and not path.exists()
    variants._broken(app)
    assert variants.last_migration(app)[:2] == (variants.BROKEN, before)
