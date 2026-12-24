# SPDX-License-Identifier: AGPL-3.0-only
"""Both kinds of work with a scripted server in the real sandbox: what a hostile server reaches, and what a person gets to read."""
from __future__ import annotations

import csv
import io
import json
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from pados.dev_factory.sandbox import Sandbox, SandboxUnavailable
from pados.dev_factory.sandbox.toolchain import prepare, readable_inside
from pados.packs.language_servers import find_name, problems, servers, session
from pados.packs.language_servers.install import digest_of
from pados.packs.language_servers.servers import KnownServer
from pados.work_kinds.contract import Outcome, ToolInput, ToolRefused, ToolResult

PYTHON = str(getattr(sys, "_base_executable", sys.executable))
FILES = {"a.py": "# 你好 😀\nx = '😀'; target = 1  # =cmd() \u202e|\n", "sub/b.py": "from a import target\n", "p.py": "import p\n"}
Ask = Callable[..., ToolResult]


@dataclass(frozen=True)
class Scripted(KnownServer):
    """The scripted server, started by the Python of the sandbox."""

    words: tuple[str, ...] = ()

    def command(self, folder: Path) -> list[str]:
        python = prepare(PYTHON, folder.parents[2] / "factory-toolchains", project=()).python
        return [python, "-I", str(folder / "package" / "fake_server.py"), *self.words]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    made = tmp_path / "project"
    for name, text in {**FILES, "secret.txt": "private", "pyrightconfig.json": "{}"}.items():
        (made / name).parent.mkdir(parents=True, exist_ok=True)
        (made / name).write_text(text, encoding="utf-8", newline="\n")
    monkeypatch.chdir(made)
    return made


@pytest.fixture
def ask(root: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Ask:
    area = tmp_path_factory.getbasetemp().parent / f"language-servers-{uuid4().hex[:8]}"  # beside the shared copy of Python
    copy = area / "copies" / "scripted"
    copy.mkdir(parents=True)
    readable_inside(copy)
    (copy / "package").mkdir()
    shutil.copyfile(Path(__file__).with_name("fake_server.py"), copy / "package" / "fake_server.py")
    digest = digest_of(copy)

    def _ask(how: str, *secrets: Path, kind: str = "places", seconds: int = 60, **values: Any) -> ToolResult:
        known = Scripted("scripted", "Scripted", "scripted", (), (1, 0, 0), {".py": "python"}, (), not_found=frozenset({"reportMissingImports"}),
                         words=(how, *map(str, secrets)))
        monkeypatch.setattr(session, "SERVERS", {"scripted": known})
        monkeypatch.setattr(session, "SECONDS", seconds)
        given = {"name": "scripted", "label": "Scripted", "version": "1.0.0", "sha256": digest, "folder": str(copy), "area": str(area)}
        place = {"file": "a.py", "line": "2", "name": "target"} if kind == "places" else {}
        tool = find_name.find_name if kind == "places" else problems.find_problems
        try:
            return tool(ToolInput("Try *this*", "", {"server": given, "language": "en", **place, **values}, {}))
        except ToolRefused as exc:
            if exc.code == "LANGUAGE_SERVER_NO_SANDBOX" and sys.platform != "win32":
                pytest.skip(f"this Linux host cannot provide the sandbox: {exc.where}")
            raise

    yield _ask  # type: ignore[misc]
    shutil.rmtree(area, ignore_errors=True)


def table(result: ToolResult, name: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(result.files[name].decode("utf-8-sig"))))


def test_definition_uses_and_the_state_of_the_files(ask: Ask, root: Path) -> None:
    done = ask("good")
    assert done.outcome is Outcome.COMPLETE, done.evidence
    rows = [(row["what"], row["file"], row["line"], row["column"]) for row in table(done, "name-places.csv")]
    assert rows == [("definition", "a.py", "2", "10"), ("use", "sub/b.py", "1", "15")]
    record, report = json.loads(done.files["result.json"]), done.files["name-places.md"].decode()
    assert {item["path"] for item in record["files"]} == set(FILES) and record["complete"] and record["server"]["version"] == "1.0.0"
    assert "Scripted 1.0.0" in report and record["state_sha256"] in report and "\\u202e" in report and "\u202e" not in report
    assert str(root) not in report + json.dumps(record) and "## What was not finished" not in report


def test_a_hostile_server_reaches_nothing_and_leaves_nothing(ask: Ask, root: Path) -> None:
    """It tries the original files, a file of the person, the network, its copy of the project and a process that stays."""
    outside = root.parent / "personal.txt"
    outside.write_text("private", encoding="utf-8")
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    if sys.platform == "win32":
        done = ask("attack", root / "a.py", root / "secret.txt", outside, kind="problems")
        assert {row["message"] for row in table(done, "problems.csv")} == {"HELD"}
    else:  # there the copy can be written, so the comparison afterwards refuses the result
        with pytest.raises(ToolRefused, match="LANGUAGE_SERVER_CHANGED_THE_COPY"):
            ask("attack", root / "a.py", root / "secret.txt", outside, kind="problems")
    assert before == {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_places_a_server_lies_about(ask: Ask) -> None:
    done = ask("liar")
    assert done.outcome is Outcome.PARTIAL and done.evidence["not_finished"] == {"UNUSABLE": 8}
    record = json.loads(done.files["result.json"])
    assert {item["path"] for item in record["definitions"]} == {"a.py", "sub/b.py"}
    assert all(item["name"] == "" for item in record["definitions_outside"])
    assert "Windows" not in done.files["name-places.md"].decode() + done.files["name-places.csv"].decode()


def test_nothing_found_is_not_a_success(ask: Ask) -> None:
    done = ask("nothing")
    report = done.files["name-places.md"].decode()
    assert done.outcome is Outcome.PARTIAL and "That does not mean there is none" in report
    assert "Other places with this name (2)" in report and "same text only" in done.files["name-places.csv"].decode()
    with pytest.raises(ToolRefused, match="LANGUAGE_SERVER_GAVE_NO_ANSWER") as refused:
        ask("dies")
    assert refused.value.where == "DIED"
    with pytest.raises(ToolRefused, match="LANGUAGE_SERVER_CANNOT_DO_THIS"):
        ask("not-able")


def test_a_flood_and_silence_end_with_the_time(ask: Ask) -> None:
    for how in ("never", "chatter"):
        with pytest.raises(ToolRefused, match="LANGUAGE_SERVER_GAVE_NO_ANSWER") as refused:
            ask(how, seconds=3)
        assert refused.value.where in (("TIMEOUT",) if how == "never" else ("TIMEOUT", "PROTOCOL"))  # the flood may reach its limit first


def test_problems_with_their_place_and_what_they_may_come_from(ask: Ask, root: Path) -> None:
    done = ask("good", kind="problems")
    rows = {row["file"]: row for row in table(done, "problems.csv")}
    assert done.outcome is Outcome.COMPLETE and set(rows) == set(FILES)
    assert (rows["a.py"]["line"], rows["a.py"]["column"], rows["a.py"]["rule"]) == ("1", "1", "'=cmd()")
    assert (rows["a.py"]["package_missing_in_file"], rows["p.py"]["package_missing_in_file"]) == ("no", "yes")
    report = done.files["problems.md"].decode()
    assert "Files that use packages which were not looked at (1)" in report and "\\[x\\](y)" in report and "<b>" not in report.replace("\\<b\\>", "")
    everything = report + done.files["problems.csv"].decode() + done.files["result.json"].decode()
    assert "<project>" in everything.replace("\\", "") and Path.home().name not in everything and "\u202e" not in everything
    assert {row["file"] for row in table(ask("good", kind="problems", paths="sub\np.py"), "problems.csv")} == {"sub/b.py", "p.py"}


def test_a_server_that_dies_leaves_the_rest_named(ask: Ask, root: Path) -> None:
    done = ask("partial", kind="problems")
    record = json.loads(done.files["result.json"])
    assert done.outcome is Outcome.PARTIAL and record["checked"] == ["a.py", "p.py"]
    assert record["left_out"] == [{"path": "sub/b.py", "reason": "NOT_ANSWERED"}] and "ended before it was done" in done.files["problems.md"].decode()


def test_a_file_that_could_not_be_used_keeps_the_result_partial(ask: Ask, root: Path) -> None:
    (root / "big5.py").write_bytes("# 中文 target".encode("big5"))
    for kind in ("places", "problems"):
        done = ask("good", kind=kind)
        assert done.outcome is Outcome.PARTIAL and json.loads(done.files["result.json"])["left_out"] == [{"path": "big5.py", "reason": "FILE_NOT_UTF8"}]
    with pytest.raises(ToolRefused, match="CODE_FILE_LEFT_OUT"):
        ask("good", file="big5.py", line="1")
    with pytest.raises(ToolRefused, match="CODE_FILE_LEFT_OUT"):
        ask("good", kind="problems", paths="big5.py")
    with pytest.raises(ToolRefused, match="CODE_FILES_NOT_FOUND_IN"):
        ask("good", kind="problems", paths="a.py\nnowhere")


def test_a_changed_copy_of_the_server_does_not_run(ask: Ask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Sandbox, "run", lambda *_, **__: pytest.fail("ran"))
    monkeypatch.setattr(session, "digest_of", lambda _: "0" * 64)
    with pytest.raises(ToolRefused, match="LANGUAGE_SERVER_COPY_CHANGED"):
        ask("good")


def test_without_a_sandbox_nothing_runs(ask: Ask, monkeypatch: pytest.MonkeyPatch) -> None:
    def _none(_: Sandbox) -> Sandbox:
        raise SandboxUnavailable("SANDBOX_TOOLS_MISSING")

    monkeypatch.setattr(Sandbox, "__enter__", _none)
    monkeypatch.setattr(Sandbox, "run", lambda *_, **__: pytest.fail("ran"))
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(ToolRefused, match="LANGUAGE_SERVER_NO_SANDBOX"):
        ask("good")


def test_a_name_in_too_many_files_is_said(ask: Ask, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (root / "c.py").write_text("target = 2\n", encoding="utf-8")
    monkeypatch.setattr(find_name, "OPEN_MAX", 1)
    done = ask("good")
    assert done.outcome is Outcome.PARTIAL and done.evidence["not_finished"] == {"NOT_OPENED": 1}
    assert "not told to open 1 of them" in done.files["name-places.md"].decode()


def test_a_project_made_of_the_name_holds_only_some_places_and_every_file(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("m.py", "n.py", "o.py"):
        (root / name).write_text("zz " * 100_000, encoding="utf-8")
    monkeypatch.setattr(find_name, "PLACES_MAX", 10)
    places, files = find_name.mentions(find_name.read_project(root, {".py"}), "zz")
    assert len(places) == 11 and files == ["m.py", "n.py", "o.py"]


# --- the place a person names -------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("change", "code"), [
    ({"line": "9"}, "CODE_LINE_NOT_IN_THE_FILE"), ({"line": "1"}, "CODE_NAME_NOT_THERE"), ({"name": "arge"}, "CODE_NAME_NOT_THERE"),
    ({"file": "no.py"}, "PROJECT_PATH_NOT_FOUND"), ({"file": "secret.txt"}, "PROJECT_PATH_NOT_FOUND"), ({"column": "3"}, "CODE_NAME_NOT_THERE"),
    ({"line": "2.5"}, "CODE_PLACE_NOT_A_WHOLE_NUMBER")])
def test_a_place_that_is_not_there_is_said_before_anything_runs(root: Path, monkeypatch: pytest.MonkeyPatch, change: dict[str, str], code: str) -> None:
    project = find_name.read_project(root, {".py"})
    with pytest.raises(ToolRefused, match=code):
        find_name.target_of({"file": "a.py", "line": "2", "name": "target", **change}, project)


def test_a_name_that_stands_twice_on_a_line_needs_its_place(root: Path) -> None:
    (root / "c.py").write_text("😀 = f(x, x)\n", encoding="utf-8")
    project = find_name.read_project(root, {".py"})
    with pytest.raises(ToolRefused, match="CODE_NAME_SEVERAL_TIMES") as refused:
        find_name.target_of({"file": "c.py", "line": "1", "name": "x"}, project)
    assert refused.value.where == "7, 10"
    assert find_name.target_of({"file": "c.py", "line": "1", "name": "x", "column": "10"}, project).column == 10


@pytest.mark.parametrize(("change", "code"), [
    ({"file": "../a.py"}, "PROJECT_PATH_INVALID"), ({"file": "a.py\nb.py"}, "PROJECT_PATH_INVALID"), ({"name": "a b"}, "CODE_NAME_IS_NOT_ONE_WORD"),
    ({"file": "a.ts"}, "LANGUAGE_SERVER_READS_OTHER_FILES"), ({"column": "1.5"}, "CODE_PLACE_NOT_A_WHOLE_NUMBER")])
def test_a_mistake_is_said_when_a_person_asks(change: dict[str, str], code: str) -> None:
    with pytest.raises(ToolRefused, match=code):
        find_name.check({"server": "pyright", "file": "a.py", "line": "1", "name": "x", **change})


def test_the_list_of_servers_is_closed_and_fixed() -> None:
    assert set(servers.SERVERS) == {"pyright", "basedpyright", "typescript"}
    for known in servers.SERVERS.values():
        command = known.command(Path("/copy"))
        assert Path(command[0]).is_relative_to(Path("/copy")) and command[-1] == "--stdio" and replace(known) == known
    with pytest.raises(ToolRefused, match="LANGUAGE_SERVER_NOT_ALLOWED"):
        session.allowed_of({"name": "bash"})
