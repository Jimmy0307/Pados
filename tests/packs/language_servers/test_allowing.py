# SPDX-License-Identifier: AGPL-3.0-only
"""Finding an installed server, the copy PADOS uses, the list of the owner, and how a request and its approval name a server."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from typer.testing import CliRunner
from windows_links import create_link_or_skip

from pados.cli import language_server as cli
from pados.config import get_settings
from pados.enterprise.classification import DataClassification
from pados.identity.person import NotConfirmed
from pados.packs.language_servers import install, proof
from pados.packs.language_servers.install import digest_of, discard, find, keep
from pados.packs.language_servers.servers import GUARD, GUARD_SOURCE, NODE, SERVERS, platform_package
from pados.work_kinds import inputs, registry
from pados.work_kinds.inputs import InputRefused
from pados.work_kinds.language_servers import AllowedServer, LanguageServers, ServerNotUsable
from pados.work_kinds.project_checks import CheckError, RegisteredChecks
from pados.work_management.request_routes import _refusal
from pados.work_management.tasks import bind_plain
from pados.work_management.common import WorkRefused

PYRIGHT, TYPESCRIPT = SERVERS["pyright"], SERVERS["typescript"]
PROJECT = str(uuid4())
ONE = AllowedServer(name="pyright", label="Pyright", version="1.1.414", sha256="a" * 64)
ASKED = {"server": "pyright", "file": "a.py", "line": "2", "name": "target", "language": "en"}


def package(modules: Path, name: str, version: str = "1.1.414", said: str | None = None) -> Path:
    folder = modules / name
    folder.mkdir(parents=True)
    (folder / "package.json").write_text(json.dumps({"name": said or name, "version": version}), encoding="utf-8")
    (folder / "langserver.index.js").write_text("// server", encoding="utf-8")
    return folder


@pytest.fixture
def programs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An npm folder on the PATH, as npm lays it out on this system, with a Node.js."""
    folder = tmp_path / "npm" if sys.platform == "win32" else tmp_path / "npm" / "bin"
    folder.mkdir(parents=True)
    for name in ("node", "pyright-langserver", "tsc"):
        made = folder / (f"{name}.exe" if sys.platform == "win32" else name)
        made.write_text(name, encoding="utf-8")
        made.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    return folder


def modules_of(programs: Path) -> Path:
    return programs / "node_modules" if sys.platform == "win32" else programs.parent / "lib" / "node_modules"


def test_an_installed_server_is_found_by_its_package_not_by_its_command(programs: Path) -> None:
    with pytest.raises(ServerNotUsable, match="LANGUAGE_SERVER_NOT_INSTALLED") as missing:
        find(PYRIGHT)
    assert missing.value.detail == "npm install -g pyright"
    folder = package(modules_of(programs), "pyright")
    found = find(PYRIGHT)
    assert (found.version, found.package, found.node and found.node.stem) == ("1.1.414", folder.resolve(), "node")


@pytest.mark.parametrize(("version", "said", "code"), [
    ("1.1.200", None, "LANGUAGE_SERVER_TOO_OLD"), ("1.1.414", "evil", "LANGUAGE_SERVER_PACKAGE_INVALID"), ("latest", None, "LANGUAGE_SERVER_PACKAGE_INVALID")])
def test_another_package_or_an_old_one_is_refused(programs: Path, version: str, said: str | None, code: str) -> None:
    package(modules_of(programs), "pyright", version, said)
    with pytest.raises(ServerNotUsable, match=code):
        find(PYRIGHT)


def test_a_server_of_a_project_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, programs: Path) -> None:
    """``node_modules/.bin`` of a project on the PATH, and a package named from inside a project."""
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    inside = package(project / "node_modules", "pyright")
    shutil.copy(next(programs.glob("pyright-langserver*")), project)
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", os.pathsep.join((str(project), str(programs))))
    with pytest.raises(ServerNotUsable, match="LANGUAGE_SERVER_NOT_INSTALLED"):
        find(PYRIGHT)
    with pytest.raises(ServerNotUsable, match="LANGUAGE_SERVER_LIES_IN_A_PROJECT"):
        install.outside_of(find(PYRIGHT, inside), (project,))
    with pytest.raises(ServerNotUsable, match="LANGUAGE_SERVER_FOLDER_NOT_ABSOLUTE"):
        find(PYRIGHT, Path("node_modules/pyright"))


def test_typescript_is_the_program_for_this_computer(programs: Path) -> None:
    folder = package(modules_of(programs), "typescript", "7.1.2")
    with pytest.raises(ServerNotUsable, match="LANGUAGE_SERVER_PACKAGE_INVALID"):
        find(TYPESCRIPT)
    part = package(folder / "node_modules" / "@typescript", platform_package(), "7.1.2", f"@typescript/{platform_package()}")
    assert (find(TYPESCRIPT).package, find(TYPESCRIPT).node) == (part.resolve(), None)
    (folder / "package.json").write_text(json.dumps({"name": "typescript", "version": "5.9.3"}), encoding="utf-8")
    with pytest.raises(ServerNotUsable, match="LANGUAGE_SERVER_TOO_OLD"):
        find(TYPESCRIPT)


def test_the_copy_is_named_by_everything_in_it(programs: Path, tmp_path: Path) -> None:
    source = package(modules_of(programs), "pyright")
    copy, digest = keep(find(PYRIGHT), tmp_path / "copies")
    assert copy.name == f"pyright-{digest[:16]}" and digest_of(copy) == digest and {item.name for item in copy.iterdir()} == {"package", GUARD, NODE}
    assert keep(find(PYRIGHT), tmp_path / "copies") == (copy, digest)
    (source / "langserver.index.js").write_text("// an update", encoding="utf-8")
    assert digest_of(copy) == digest and keep(find(PYRIGHT), tmp_path / "copies")[1] != digest
    (copy / "new.txt").write_text("x", encoding="utf-8")
    assert digest_of(copy) != digest
    discard(tmp_path / "copies", "pyright")
    assert list((tmp_path / "copies").iterdir()) == []


def test_a_package_with_a_link_is_refused(programs: Path, tmp_path: Path) -> None:
    source = package(modules_of(programs), "pyright")
    (tmp_path / "private").mkdir()
    create_link_or_skip(tmp_path / "private", source / "linked", directory=True)
    with pytest.raises(ServerNotUsable, match="LANGUAGE_SERVER_PACKAGE_HAS_LINKS"):
        keep(find(PYRIGHT), tmp_path / "copies")
    assert list((tmp_path / "copies").iterdir()) == []


def test_the_guard_lets_the_server_start_no_program(tmp_path: Path) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed here")
    (tmp_path / "guard.cjs").write_text(GUARD_SOURCE, encoding="utf-8")
    said = subprocess.run([node, "--require", str(tmp_path / "guard.cjs"), "-e", "import('node:child_process').then(m => { let n = 0; for (const f of "
                           "['spawn','spawnSync','exec','execSync','execFile','execFileSync','fork']) { try { m.default[f]('node') } catch (e) { n += e.code === 'ENOENT' } }"
                           " console.log(n) })"], capture_output=True, text=True, check=True, timeout=60)
    assert said.stdout.strip() == "7"


# --- the list, the request and the approval -----------------------------------------------------------------------------
@pytest.fixture
def owned(tmp_path: Path) -> LanguageServers:
    return LanguageServers(tmp_path / "language-servers.json", tmp_path / "area")


def kind(name: str = "CODE_NAME_PLACES") -> Any:
    found = registry.work_kind(name)
    assert found is not None
    return found


def bound(checks: RegisteredChecks | None, **change: str) -> dict[str, Any]:
    return inputs.bind(kind(), {**ASKED, **change}, project_id=PROJECT, level=lambda: DataClassification.INTERNAL, reader=None, checks=checks)  # type: ignore[arg-type]


def step(tmp_path: Path, values: dict[str, Any], checks: RegisteredChecks) -> dict[str, Any]:
    body = json.dumps({"work": {"steps": {"1": {"kind": "CODE_NAME_PLACES", "kind_version": kind().version, "title": "T", "text": "", "values": values,
                                                "digest": inputs.digest("CODE_NAME_PLACES", values)}}}})
    folder = tmp_path / uuid4().hex
    folder.mkdir()
    path = inputs.write_job_inputs(folder, body, 1, project_id=PROJECT, level=DataClassification.INTERNAL, reader=lambda: None,  # type: ignore[arg-type,return-value]
                                   checks=lambda: checks)
    assert path is not None
    return dict(json.loads(path.read_text(encoding="utf-8")))


def test_the_approval_shows_the_exact_server_and_a_later_change_stops_the_step(owned: LanguageServers, tmp_path: Path) -> None:
    checks = RegisteredChecks(tmp_path / "checks.json", tmp_path / "checks", owned)
    owned.put(ONE)
    values = bound(checks)
    assert any("Pyright 1.1.414 (sha256 aaaaaaaaaaaa)" in line and "sandbox" in line for line in inputs.summary(kind(), values))
    assert str(tmp_path) not in json.dumps(values) and inputs.raw_values(kind(), values) == ASKED
    given = step(tmp_path, values, checks)["values"]["server"]
    assert given == {**ONE.bound(), "folder": str(owned.folder(ONE)), "area": str(owned.area)}
    owned.put(ONE.model_copy(update={"sha256": "b" * 64}))
    assert step(tmp_path, values, checks)["refused"] == "LANGUAGE_SERVER_CHANGED"
    owned.remove("pyright")
    assert step(tmp_path, values, checks)["refused"] == "LANGUAGE_SERVER_CHANGED"


def test_the_order_of_the_servers_does_not_depend_on_when_they_were_allowed(owned: LanguageServers) -> None:
    for name in ("typescript", "pyright", "basedpyright", "pyright"):
        owned.put(ONE.model_copy(update={"name": name}))
    assert [item.name for item in owned.allowed()] == ["basedpyright", "pyright", "typescript"]


def test_a_server_that_is_not_allowed_can_not_be_asked_for(owned: LanguageServers, tmp_path: Path) -> None:
    for checks in (None, RegisteredChecks(tmp_path / "c.json", tmp_path), RegisteredChecks(tmp_path / "c.json", tmp_path, owned)):
        with pytest.raises(InputRefused, match="LANGUAGE_SERVER_NOT_ALLOWED|PROJECT_CHECK_NOT_REGISTERED"):
            bound(checks)
    with pytest.raises(WorkRefused, match="LANGUAGE_SERVER_NOT_ALLOWED"):
        bind_plain(kind(), ASKED)
    with pytest.raises(InputRefused, match="LANGUAGE_SERVER_READS_OTHER_FILES"):
        bound(None, file="a.ts")


def test_the_form_offers_what_is_allowed_and_says_when_nothing_is() -> None:
    field = registry.kind_view(kind(), servers=(ONE,))["inputs"][0]
    assert field["kind"] == "CHOICE" and field["choices"] == [{"value": "pyright", "label": {"zh": "Pyright 1.1.414", "en": "Pyright 1.1.414"}}]
    assert registry.kind_view(kind())["inputs"][0]["choices"] == []
    assert (_refusal(kind(), False, (), ()), _refusal(kind("CODE_PROBLEMS"), False, (), (ONE,))) == ("LANGUAGE_SERVERS_NONE", None)
    assert _refusal(kind("PYTHON_SYMBOLS"), False, (), ()) is None


@pytest.mark.parametrize("text", ["{", '{"schema":"other","servers":[]}', '{"schema":"pados.language-servers.v1","servers":[{"name":"../x","label":"x","version":"1","sha256":"a"}]}'])
def test_a_damaged_list_allows_nothing(owned: LanguageServers, text: str) -> None:
    owned.path.write_text(text, encoding="utf-8")
    with pytest.raises(CheckError, match="LANGUAGE_SERVERS_FILE_INVALID"):
        owned.allowed()


# --- the command --------------------------------------------------------------------------------------------------------
@pytest.fixture
def command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, programs: Path) -> Any:
    monkeypatch.setenv("PADOS_LANGUAGE_SERVERS", str(tmp_path / "allowed.json"))
    monkeypatch.setenv("PADOS_PROVIDERS_SETUP", str(tmp_path / "providers.json"))  # beside it a checkout keeps its folders
    get_settings.cache_clear()
    yield lambda *words: CliRunner().invoke(cli.language_server_app, list(words))
    get_settings.cache_clear()


def test_the_command_says_what_is_missing_and_needs_a_person(command: Any, programs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "at_terminal", lambda: True)
    said = command("allow", "pyright")
    assert said.exit_code == 1 and "npm install -g pyright" in said.output and "PADOS installs nothing" in said.output
    assert "does not know this language server" in command("allow", "clangd").output
    package(modules_of(programs), "pyright")
    proved: list[Path] = []
    monkeypatch.setattr(proof, "prove", lambda _server, copy, _area: proved.append(copy))
    monkeypatch.setattr(install, "keep", lambda *_: pytest.fail("copied"))
    monkeypatch.setattr(cli, "at_terminal", lambda: False)
    said = command("allow", "pyright")  # nothing is copied and nothing runs before a person is there
    assert said.exit_code == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in said.output and proved == []
    assert not (tmp_path / "language-servers" / "copies").exists() and not (tmp_path / "allowed.json").exists()
    monkeypatch.setattr(install, "keep", keep)
    monkeypatch.setattr(cli, "at_terminal", lambda: True)

    def _other(*_: object) -> None:
        raise NotConfirmed("CONFIRMATION_MISMATCH")

    monkeypatch.setattr(cli, "confirmed", _other)
    assert command("allow", "pyright").exit_code == 1 and not proved[0].exists() and not (tmp_path / "allowed.json").exists()
    monkeypatch.setattr(cli, "confirmed", lambda *_: None)
    assert command("allow", "pyright").exit_code == 0 and proved[-1].is_dir()
    listed = {item["name"]: item for item in json.loads(command("list").output)["servers"]}
    assert listed["pyright"]["allowed"] and listed["pyright"]["version"] == "1.1.414" and listed["typescript"]["install"] == "npm install -g typescript"
    assert command("remove", "pyright").exit_code == 0 and not proved[-1].exists() and command("remove", "pyright").exit_code == 1


def test_a_server_that_fails_the_test_is_not_allowed(command: Any, programs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package(modules_of(programs), "pyright")
    monkeypatch.setattr(cli, "at_terminal", lambda: True)
    monkeypatch.setattr(cli, "confirmed", lambda *_: pytest.fail("asked"))

    def _fails(*_: object) -> None:
        raise ServerNotUsable("LANGUAGE_SERVER_DOES_NOT_WORK")

    monkeypatch.setattr(proof, "prove", _fails)
    said = command("allow", "pyright")
    assert said.exit_code == 1 and "gave a wrong answer" in said.output and list((tmp_path / "language-servers" / "copies").iterdir()) == []


@pytest.mark.parametrize("below", ["", "sub", "sub/deep"])
def test_a_server_of_the_checkout_is_refused_from_every_folder_in_it(command: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, below: str) -> None:
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    (project / "sub" / "deep").mkdir(parents=True)
    inside = package(project / "node_modules", "pyright")
    monkeypatch.setattr(cli, "at_terminal", lambda: True)
    monkeypatch.setattr(proof, "prove", lambda *_: pytest.fail("ran"))
    monkeypatch.chdir(project / below)
    assert "LANGUAGE_SERVER_LIES_IN_A_PROJECT" in command("allow", "pyright", "--folder", str(inside)).output
