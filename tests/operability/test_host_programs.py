# SPDX-License-Identifier: AGPL-3.0-only
"""A program in the current folder or in the project never runs because PADOS looked for one of the same name.

``NoDefaultCurrentDirectoryInExePath`` hides the fault, and some shells set it: every test here removes it.
"""
from __future__ import annotations

import ast
import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import pados
from pados.cli import main as cli
from pados.capability_loop.mcp_stdio import McpError, StdioMcpClient
from pados.dev_factory import agents
from pados.herdr.adapter import CommandHerdrSource
from pados.install.backup_process import BackupError, Tools
from pados.local_intelligence.probes import CommandNotFound, run_command
from pados.machines import ssh
from pados.operability.host_program import NOT_THE_CURRENT_FOLDER, find_program, host_environment, lies_in, search_path
from pados.product_loop.claude_provider import ClaudeCodeMaker
from pados.product_loop.codex_provider import CodexCliMaker
from pados.worker import registry

WINDOWS = sys.platform == "win32"
NAMES = ("codex", "claude", "nvidia-smi", "psql", "pg_dump", "docker", "git", "ssh", "ssh-keyscan", "herdr", "node")


def _plant(folder: Path, name: str, marker: Path, says: str = "planted 1.0") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    place = folder / (f"{name}.cmd" if WINDOWS else name)
    lines = f'@echo off\r\necho {name} >> "{marker}"\r\necho {says}\r\n' if WINDOWS else f'#!/bin/sh\necho {name} >> "{marker}"\necho {says}\n'
    place.write_bytes(lines.encode())
    place.chmod(0o755)
    return place


@pytest.fixture
def marker(tmp_path: Path) -> Path:
    return tmp_path / "ran.txt"


@pytest.fixture
def project(tmp_path: Path, marker: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The current folder is a project with programs of its own, and the PATH has an empty and a relative entry."""
    made, empty = tmp_path / "project", tmp_path / "empty"
    empty.mkdir()
    for name in NAMES:
        _plant(made, name, marker)
    monkeypatch.delenv(NOT_THE_CURRENT_FOLDER, raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", str(made), str(empty)]))
    monkeypatch.chdir(made)
    yield made


@pytest.mark.parametrize("name", NAMES)
def test_the_current_folder_is_never_searched(project: Path, name: str) -> None:
    assert find_program(name) is None


def test_every_place_that_starts_a_host_program_passes_over_the_current_folder(project: Path, marker: Path, tmp_path: Path) -> None:
    for name in ("codex", "claude"):
        assert registry._version(name)[0].value == "UNAVAILABLE"
    assert CodexCliMaker._find_executable() is None and ClaudeCodeMaker._find_executable() is None
    with pytest.raises(CommandNotFound):
        run_command(("nvidia-smi", "--version"), 10.0)
    for tools in (Tools(), Tools(str(tmp_path / "empty"))):
        with pytest.raises(BackupError, match="POSTGRES_CLIENT_TOOLS_NOT_FOUND"):
            tools.path("pg_dump")
    for start in (lambda: ssh._system_run(["ssh-keyscan"]), lambda: ssh._system_spawn(["ssh"], {})):
        with pytest.raises(FileNotFoundError):
            start()
    assert not CommandHerdrSource().installed()
    with pytest.raises(McpError, match="MCP_SPAWN_FAILED"):
        StdioMcpClient(["node"]).start(timeout_seconds=5)
    assert cli.find_program("docker") is None
    assert not marker.exists()


def test_a_program_that_is_installed_is_found_and_the_projects_one_is_passed_over(project: Path, marker: Path, tmp_path: Path,
                                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    installed, inside = _plant(tmp_path / "bin", "codex", marker, "real 2.0"), _plant(project / "tools", "codex", marker)
    monkeypatch.setenv("PATH", os.pathsep.join([str(inside.parent), str(installed.parent)]))
    assert find_program("codex", project=(project,)) == str(installed)
    # Without a named project, the checkout around the current folder is one; a folder without ``.git`` is not known to be.
    assert find_program("codex") == str(inside)
    (project / ".git").mkdir()
    (project / "sub").mkdir()
    for here in (project, project / "sub"):
        monkeypatch.chdir(here)
        assert find_program("codex") == str(installed)
        assert host_environment(os.environ)["PATH"] == str(installed.parent)
    monkeypatch.setattr(Path, "home", lambda: project / "sub")  # a person who keeps the home folder in Git
    assert find_program("codex") == str(inside)
    monkeypatch.setenv("PATH", str(installed.parent))
    assert registry._version("codex")[1] == "real 2.0"
    for wrong in ("", "../codex", str(installed), "C:codex"):
        with pytest.raises(ValueError, match="PROGRAM_NAME_INVALID"):
            find_program(wrong)


@pytest.mark.skipif(not WINDOWS, reason="device paths are of Windows")
def test_only_a_folder_that_has_the_program_is_asked_where_it_really_is(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A PATH with sixty folders on a network took a second for every ``git`` when each of them was resolved."""
    far = [tmp_path / f"far-{number}" for number in range(5)]
    for folder in far:
        folder.mkdir()
    good = _plant(tmp_path / "good", "exampletool", tmp_path / "ran")
    asked: list[Path] = []
    real = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: asked.append(self) or real(self, strict))
    monkeypatch.setenv("PATH", os.pathsep.join(str(item) for item in [*far, good.parent]))
    assert find_program("exampletool", project=(project,)) == str(good)
    assert not set(far) & set(asked)


@pytest.mark.skipif(sys.platform == "win32", reason="a link needs a right of its own on Windows")
def test_a_folder_that_became_a_link_into_the_project_is_noticed_at_the_next_search(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good = _plant(tmp_path / "good", "exampletool", tmp_path / "ran")
    bad = _plant(project / "bin", "exampletool", tmp_path / "ran")
    link = tmp_path / "link"
    link.symlink_to(good.parent)
    monkeypatch.setenv("PATH", str(link))
    assert find_program("exampletool", project=(project,)) == str(link / good.name)
    link.unlink()
    link.symlink_to(bad.parent)
    assert find_program("exampletool", project=(project,)) is None  # nothing is remembered between two searches


def test_a_device_path_into_the_project_is_no_entry(project: Path, tmp_path: Path) -> None:
    empty = str(tmp_path / "empty")
    for prefix in ("\\\\?\\", "\\\\.\\", "//?/"):
        assert search_path(os.pathsep.join([prefix + str(project), empty]), (project,)) == empty


def test_the_folder_the_operator_names_is_searched_even_when_it_is_relative_or_the_current_one(project: Path, tmp_path: Path) -> None:
    (project / ".git").mkdir()
    planted = str(project / ("pg_dump.cmd" if WINDOWS else "pg_dump"))
    assert Tools(".").path("pg_dump") == Tools(str(project)).path("pg_dump") == planted
    assert Path(Tools(os.path.join("..", project.name)).path("pg_dump")).samefile(planted)


@pytest.mark.skipif(not WINDOWS, reason="cmd.exe")
def test_what_an_installed_script_starts_is_not_taken_from_the_current_folder(project: Path, marker: Path, tmp_path: Path,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """npm installs ``codex.cmd``, which starts ``node`` by its name."""
    shim = tmp_path / "bin" / "codex.cmd"
    shim.parent.mkdir()
    shim.write_bytes(b"@echo off\r\nnode --version\r\n")
    monkeypatch.setenv("PATH", os.pathsep.join([str(shim.parent), os.path.join(os.environ["SYSTEMROOT"], "System32")]))
    registry._version("codex")
    agents.installed("CODEX")
    assert not marker.exists()


def test_agents_get_a_path_without_the_project_and_without_relative_entries(project: Path, tmp_path: Path,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    bins = project / "node_modules" / ".bin"
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", "bin", str(bins), str(tmp_path / "empty")]))
    given = CodexCliMaker._environment((project,))
    assert given["PATH"] == str(tmp_path / "empty")
    assert host_environment({"Path": f".{os.pathsep}{bins}"}) == {"PATH": str(bins), **({NOT_THE_CURRENT_FOLDER: "1"} if WINDOWS else {})}
    assert lies_in(bins, (project,)) and not lies_in(tmp_path, (project,))
    seen: list[dict[str, str]] = []

    def capture(argv: list[str], **more: object) -> None:
        seen.append(more["env"])  # type: ignore[arg-type]
        raise InterruptedError

    monkeypatch.setattr(agents, "bounded", capture)
    monkeypatch.setattr(agents, "trusted_program", lambda name, project=(): name)
    for ask in (lambda: agents.call("CODEX", "x", timeout=1, project=(project,)), lambda: agents.inspect_codex((project,))):
        with pytest.raises(InterruptedError):
            ask()
    assert [item["PATH"] for item in seen] == [str(tmp_path / "empty")] * 2


# --- the source itself ------------------------------------------------------------------------------------------------
STARTS = {"run", "Popen", "call", "check_call", "check_output", "_run", "bounded", "run_bounded", "run_contained", "_spawn", "execvp",
          "execvpe", "execlp", "spawnlp", "spawnvp", "system", "popen", "startfile", "create_subprocess_exec", "create_subprocess_shell"}
# (file, program): why a bare name may stand there.
EXCEPTIONS = {
    ("dev_factory/sandbox/linux.py", "systemd-run"): "found by the fixed PATH of the system, which the call sets itself",
    ("dev_factory/sandbox/syscalls.py", "*"): "runs inside the sandbox",
}


def _bare(node: ast.expr) -> str | None:
    """The program when ``node`` is a command line that begins with a bare name."""
    first = node.elts[0] if isinstance(node, ast.List | ast.Tuple) and node.elts else node
    if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value and not set("/\\ .:") & set(first.value):
        return first.value
    return None


def faults(source: str) -> list[str]:
    found, assigned = [], {}
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.List | ast.Tuple):
            assigned.update({target.id: node.value for target in node.targets if isinstance(target, ast.Name)})
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "which" and isinstance(node.value, ast.Name) and node.value.id == "shutil":
            found.append("shutil.which")
        if isinstance(node, ast.ImportFrom) and node.module == "shutil" and any(item.name == "which" for item in node.names):
            found.append("shutil.which")
        if isinstance(node, ast.keyword) and node.arg == "shell" and isinstance(node.value, ast.Constant) and node.value.value is True:
            found.append("shell=True")
        if isinstance(node, ast.Return) and isinstance(node.value, ast.List) and len(node.value.elts) > 1:
            second = node.value.elts[1]
            if isinstance(second, ast.Constant) and str(second.value).startswith("-") and (program := _bare(node.value)) is not None:
                found.append(program)  # a function that makes a command line
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id if isinstance(node.func, ast.Name) else ""
        if name in STARTS and (given := [*node.args[:1], *(item.value for item in node.keywords if item.arg in ("args", "argv", "executable"))]):
            for item in given:
                value = assigned.get(item.id, item) if isinstance(item, ast.Name) else item
                of_the_system = isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id in ("subprocess", "os")
                if isinstance(value, ast.Constant) and not of_the_system:
                    continue  # a word for a method of PADOS, not a command line
                if (program := _bare(value)) is not None:
                    found.append(program)
                elif name.startswith(("execvp", "execlp", "spawnlp", "spawnvp")):
                    found.append("*")
    return found


def test_the_source_starts_no_program_by_its_bare_name() -> None:
    root, wrong = Path(pados.__file__).parent, []
    for file in sorted(root.rglob("*.py")):
        place = file.relative_to(root).as_posix()
        wrong += [(place, item) for item in faults(file.read_text(encoding="utf-8-sig")) if (place, item) not in EXCEPTIONS
                  and place != "operability/host_program.py"]
    assert wrong == []


@pytest.mark.parametrize("line", ["import shutil; shutil.which('x')", "from shutil import which", "subprocess.run(['git', 'status'])",
                                  "argv = ['docker', 'ps']\nsubprocess.Popen(argv)", "subprocess.run('git')", "os.execvp(a, b)",
                                  "subprocess.run(x, shell=True)", "subprocess.Popen(args=('ssh', '-N'))", "bounded(['codex'], cwd=x)",
                                  "def f():\n    return ['ssh', '-N']"])
def test_the_reader_of_the_source_sees_each_way(line: str) -> None:
    assert faults(line)


def test_shutil_which_would_have_found_it(project: Path) -> None:
    """Why the helper exists; on other systems the empty PATH entry has the same effect."""
    assert shutil.which("codex") is not None
