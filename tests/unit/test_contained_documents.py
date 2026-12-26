# SPDX-License-Identifier: AGPL-3.0-only
"""What a worker that reads a document can reach on Windows, tried by a worker that really tries."""
from __future__ import annotations

import ast
import json
import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from pados.execution import app_container, container_leftovers, contained_program
from pados.execution.bounded_process import MIB, BoundedRunError, ProcessBudget, RunFailure, limits_token, run_bounded
from pados.execution.windows_job import ContainmentError
from pados.install.home import resolve_home
from tests.windows_links import create_link_or_skip

SRC = Path(__file__).resolve().parents[2] / "src" / "pados"
windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows AppContainer")
BUDGET = ProcessBudget(wall_seconds=60.0, cpu_seconds=30, memory_bytes=512 * MIB)
TRIES = """
import json, os, socket, subprocess, sys
port, datagrams, secret, folder = json.loads(sys.stdin.read())
def can(action):
    try: action(); return True
    except (OSError, ValueError): return False
def connect(address):
    socket.create_connection(address, 3).close()
def udp():
    socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", datagrams))
def listen():
    s = socket.create_server(("127.0.0.1", 0)); c = socket.create_connection(s.getsockname(), 3); c.close(); s.close()
can(udp)  # Windows says "sent" also when it drops the datagram, so the receiver tells
found = {
    "loopback": can(lambda: connect(("127.0.0.1", port))),
    "resolve": can(lambda: socket.getaddrinfo("example.com", 443)),
    "read": can(lambda: open(secret, "rb").read(1)),
    "list": can(lambda: os.listdir(folder)),
    "write": can(lambda: open(os.path.join(folder, "written"), "w").close()),
    "write_program": can(lambda: open(os.path.join(sys.prefix, "Lib", "written.py"), "w").close()),
    "child": can(lambda: subprocess.run([sys.executable, "-c", "pass"], check=True)),
    "cmd": can(lambda: subprocess.run([os.path.join(os.environ["SYSTEMROOT"], "System32", "cmd.exe"), "/c", "exit"], check=True)),
}
sys.stdout.write(json.dumps({"found": found, "environment": sorted(os.environ), "program": sys.executable}))
"""


def _run(code: str, stdin: bytes = b"", *, confined: bool = True, env: dict[str, str] | None = None) -> bytes:
    done = run_bounded([sys.executable, "-I", "-B", "-c", code, limits_token(BUDGET)], stdin=stdin, env=env or {},
                       budget=BUDGET, self_limiting=True, confined=confined)
    assert done.returncode == 0, done
    return done.stdout


def _tried(folder: Path, *, confined: bool) -> dict[str, Any]:
    private = folder / "private.txt"
    private.write_text("synthetic", encoding="utf-8")
    with closing(socket.create_server(("127.0.0.1", 0))) as listener, \
            closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as receiver:
        receiver.bind(("127.0.0.1", 0))
        asked = json.dumps([listener.getsockname()[1], receiver.getsockname()[1], str(private), str(folder)]).encode()
        told = dict(json.loads(_run(TRIES, asked, confined=confined)))
        receiver.settimeout(0.5)
        try:
            told["found"]["udp"] = bool(receiver.recv(1))
        except TimeoutError:
            told["found"]["udp"] = False
        return told


@windows
def test_a_worker_reaches_no_network_no_file_of_the_user_and_no_other_program(tmp_path: Path) -> None:
    told = _tried(tmp_path, confined=True)
    assert [name for name, reached in told["found"].items() if reached] == []
    assert not (tmp_path / "written").exists()
    assert Path(told["program"]).is_relative_to(contained_program.cache_folder())
    assert not {"PATH", "USERNAME", "PADOS_DB_PASSWORD"} & set(told["environment"])


@windows
def test_the_same_tries_succeed_without_the_container(tmp_path: Path) -> None:
    """Otherwise the test above would prove nothing."""
    found = _tried(tmp_path, confined=False)["found"]
    assert found["loopback"] and found["udp"] and found["read"] and found["list"] and not found["child"]


@windows
def test_the_input_arrives_and_the_answer_leaves_whole() -> None:
    data = os.urandom(3 * MIB)
    assert _run("import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())", data) == data


@windows
def test_every_run_has_a_container_of_its_own_that_goes_with_it(monkeypatch: pytest.MonkeyPatch) -> None:
    names: list[str] = []
    real = app_container.register
    monkeypatch.setattr(app_container, "register", lambda name, text: (names.append(name), real(name, text))[1])
    _run("pass")
    _run("pass")
    assert len(set(names)) == 2 and not set(names) & set(container_leftovers.registered())
    assert all(container_leftovers.OWN.fullmatch(name) for name in names)


@windows
@pytest.mark.parametrize("step", ["register", "_launch", "start", "admit"])
def test_without_a_container_nothing_runs(step: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(*_: Any, **__: Any) -> None:
        raise ContainmentError("SANDBOX_CONTAINER_UNAVAILABLE")

    ran = tmp_path / "ran"
    if step == "admit":
        monkeypatch.setattr(contained_program, "cache_folder", lambda: tmp_path / "cache")
        monkeypatch.setattr(contained_program, "admit", refused)
    else:
        monkeypatch.setattr(app_container, step, refused)
    with pytest.raises(BoundedRunError) as told:
        _run(f"open({str(ran)!r}, 'w').close()")
    assert told.value.reason in {RunFailure.ISOLATION_UNAVAILABLE, RunFailure.START_FAILED} and not ran.exists()


@windows
def test_a_document_is_refused_with_its_reason_when_there_is_no_container(monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.corpus.pdf_isolation import run_pdf_parse
    from pados.project_knowledge.errors import KnowledgeError
    from pados.project_knowledge.extraction import _document
    from pados.project_knowledge.formats import format_of

    def refused(*_: Any, **__: Any) -> None:
        raise ContainmentError("SANDBOX_CONTAINER_UNAVAILABLE")

    monkeypatch.setattr(app_container, "register", refused)
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_ISOLATION_UNAVAILABLE"):
        _document(format_of("a.csv"), b"a,b\n1,2\n")
    assert run_pdf_parse(b"%PDF-1.4\n").code == "PDF_ISOLATION_UNAVAILABLE"


# --- the program copies ------------------------------------------------------------------------------------------------
@pytest.fixture
def small(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, Path]]:
    """An engine of two files, and an empty cache."""
    source = tmp_path / "engine"
    source.mkdir()
    for name in ("engine.exe", "one.dll", "readme.txt"):
        (source / name).write_bytes(name.encode())
    monkeypatch.setattr(contained_program, "cache_folder", lambda: tmp_path / "cache")
    yield source / "engine.exe", tmp_path / "cache"


@windows
def test_a_copy_holds_the_program_files_only_and_is_used_again(small: tuple[Path, Path]) -> None:
    program, cache = small
    copy = contained_program.engine(program)
    assert sorted(item.name for item in copy.parent.iterdir()) == ["engine.exe", "one.dll", contained_program._CONTENTS]
    made = copy.stat().st_ctime_ns
    assert contained_program.engine(program) == copy and copy.stat().st_ctime_ns == made
    assert [item.name for item in cache.iterdir()] == [copy.parent.name]


@windows
def test_a_damaged_copy_is_made_again_and_a_changed_program_gets_its_own(small: tuple[Path, Path]) -> None:
    program, _ = small
    copy = contained_program.engine(program)
    (copy.parent / "one.dll").unlink()
    contained_program._READY.clear()  # another start of PADOS
    assert contained_program.engine(program) == copy and (copy.parent / "one.dll").read_bytes() == b"one.dll"
    shutil.rmtree(copy.parent)  # the owner emptied the cache while PADOS runs
    assert contained_program.engine(program).is_file()
    program.write_bytes(b"a newer engine")
    newer = contained_program.engine(program)
    assert newer.parent != copy.parent and newer.read_bytes() == b"a newer engine"


@windows
@pytest.mark.parametrize("damage", ["same size", "file", "empty folder", "no list of contents", "another file", "another file in a folder"])
def test_whatever_stands_in_the_place_of_a_copy_the_next_start_makes_it_again(damage: str, small: tuple[Path, Path]) -> None:
    program, cache = small
    copy = contained_program.engine(program)
    if damage == "same size":
        (copy.parent / "one.dll").write_bytes(bytes(len("one.dll")))
    elif damage == "another file":
        (copy.parent / "json.py").write_text("raise SystemExit(9)", encoding="utf-8")
    elif damage == "another file in a folder":
        (copy.parent / "Lib").mkdir()
        (copy.parent / "Lib" / "json.py").write_text("raise SystemExit(9)", encoding="utf-8")
    elif damage == "no list of contents":
        (copy.parent / contained_program._CONTENTS).unlink()
    else:
        shutil.rmtree(copy.parent)
        copy.parent.write_bytes(b"") if damage == "file" else copy.parent.mkdir()
    contained_program._READY.clear()  # another start of PADOS
    assert contained_program.engine(program) == copy and (copy.parent / "one.dll").read_bytes() == b"one.dll"
    assert [item.name for item in cache.iterdir()] == [copy.parent.name] and not list(copy.parent.rglob("json.py"))


@windows
def test_a_link_in_the_place_of_a_copy_goes_and_its_target_stays(small: tuple[Path, Path], tmp_path: Path) -> None:
    program, _ = small
    copy = contained_program.engine(program)
    kept = copy.parent.rename(tmp_path / "elsewhere")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(copy.parent), str(kept)], check=True, capture_output=True)
    contained_program._READY.clear()
    assert contained_program.engine(program) == copy and not copy.parent.is_junction()
    assert sorted(item.name for item in kept.iterdir()) == ["engine.exe", "one.dll", contained_program._CONTENTS]


@windows
@pytest.mark.parametrize("place", ["beside the program", "in a folder"])
def test_a_link_inside_a_copy_goes_and_its_target_stays(place: str, small: tuple[Path, Path], tmp_path: Path) -> None:
    program, _ = small
    copy = contained_program.engine(program)
    kept = tmp_path / "of the person"
    (kept / "deeper").mkdir(parents=True)
    (kept / "deeper" / "letter.txt").write_text("stays", encoding="utf-8")
    link = copy.parent / "Lib" if place == "beside the program" else copy.parent / "Lib" / "inside"
    link.parent.mkdir(exist_ok=True)
    create_link_or_skip(kept, link, directory=True)
    contained_program._READY.clear()  # another start of PADOS
    assert contained_program.engine(program) == copy and not (copy.parent / "Lib").exists()
    assert (kept / "deeper" / "letter.txt").read_text(encoding="utf-8") == "stays"


@windows
def test_a_reader_whose_program_was_damaged_while_pados_runs_starts_after_one_repair(tmp_path: Path,
                                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contained_program, "cache_folder", lambda: tmp_path / "cache")
    program = contained_program.python()
    for name in ("python.exe", f"python{sys.version_info[0]}{sys.version_info[1]}.dll", "Lib/encodings/__init__.py"):
        place = program.parent / name
        place.write_bytes(bytes(place.stat().st_size))
        assert _run("import sys; sys.stdout.write('read')") == b"read", name


@windows
def test_a_program_that_fails_by_itself_is_not_run_again(monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[str] = []
    real = app_container.register
    monkeypatch.setattr(app_container, "register", lambda name, text: (runs.append(name), real(name, text))[1])
    with pytest.raises(AssertionError):
        _run("raise SystemExit(3)")
    assert len(runs) == 1


@windows
def test_a_copy_that_no_process_uses_is_removed_at_once(small: tuple[Path, Path]) -> None:
    program, cache = small
    old, used, other_kind = (cache / f"{kind}-{letter * 24}" for kind, letter in (("engine", "a"), ("engine", "b"), ("data", "a")))
    killed, building, foreign = cache / f"{old.name}.999999999.building", cache / f"{old.name}.{os.getpid()}.building", cache / "of-the-owner"
    for folder in (old, used, other_kind, killed, building, foreign):
        folder.mkdir(parents=True)
    code = ("import sys; from pathlib import Path; from pados.execution import container_leftovers as c, contained_program as p\n"
            "c.hold(p._mark(Path(sys.argv[1]))); print('held', flush=True); sys.stdin.read()")
    with subprocess.Popen([sys.executable, "-c", code, str(used)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as other:
        assert other.stdout is not None and other.stdout.readline().strip() == b"held"
        mine = contained_program.engine(program).parent
        assert {item.name for item in cache.iterdir()} == {item.name for item in (mine, used, other_kind, building, foreign)}
        other.communicate()
    contained_program._READY.clear()  # another start of PADOS, after the other one ended
    contained_program.engine(program)
    assert not used.exists() and mine.exists()


def test_a_pados_that_runs_from_its_source_keeps_out_of_an_installed_one(tmp_path: Path) -> None:
    """In a fresh process, which no fixture reaches."""
    code = "from pados.execution.contained_program import cache_folder; print(ascii(str(cache_folder())))"
    source = {key: value for key, value in os.environ.items() if key not in {"PADOS_HOME", "PADOS_CONFIG_FILE"}}
    asked = [sys.executable, "-c", code]
    told = Path(ast.literal_eval(subprocess.run(asked, env=source, capture_output=True, text=True, check=True).stdout))
    assert told.is_relative_to(SRC.parents[1]) and not told.is_relative_to(resolve_home(source))
    trial = {**source, "PADOS_HOME": str(told.parent / "home")}  # alone it is enough: nothing goes into the checkout
    for installed in (trial, {**trial, "PADOS_CONFIG_FILE": str(told / "none.env")}):
        told = Path(ast.literal_eval(subprocess.run(asked, env=installed, capture_output=True, text=True, check=True).stdout))
        assert told == Path(trial["PADOS_HOME"]) / "cache" / "contained"
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "pados.env").write_text("", encoding="utf-8")  # an installation that this source is not
    told = Path(ast.literal_eval(subprocess.run(asked, env={**source, "PADOS_HOME": str(tmp_path)}, capture_output=True, text=True, check=True).stdout))
    assert told.is_relative_to(SRC.parents[1]) and not told.is_relative_to(tmp_path)


@windows
@pytest.mark.parametrize("name", ["with a blank", "\u738b\u5c0f\u660e \u6587\u4ef6", "long-" + "x" * 60])
def test_the_place_of_pados_may_have_any_name(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / name
    monkeypatch.setattr(contained_program, "cache_folder", lambda: home / "cache" / "contained")
    code = "import pados.project_knowledge.parsers, pypdf, sys; sys.stdout.write(ascii(sys.prefix))"
    assert name in ast.literal_eval(_run(code).decode())


# --- every path of a document ------------------------------------------------------------------------------------------
def test_every_program_that_reads_a_document_is_confined() -> None:
    """A new call of the runner has to be confined or to be named here with its reason."""
    open_calls = set()
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in {
                    "run_bounded", "run_contained"}:
                options = {item.arg: item.value for item in node.keywords}
                confined = options.get("confined")
                if not (isinstance(confined, ast.Constant) and confined.value is True) and "launch" not in options:
                    open_calls.add(path.relative_to(SRC).as_posix())
    assert open_calls == {
        "packs/ocr/_isolated.py",  # an engine binding of the operator, which may need its own files or a server
        "mcp_gateway/containment.py",  # a server the owner approved; its limits are told where it is approved
    }


def test_a_test_that_would_use_the_real_folder_of_the_person_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PADOS_HOME")
    with pytest.raises(pytest.fail.Exception, match="real PADOS folder"):
        resolve_home()


@pytest.mark.parametrize(("folder", "about"), [("pados-9.9.dist-info", "METADATA"), ("pados.egg-info", "PKG-INFO")])
def test_the_copy_knows_whose_packs_it_loads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str, about: str) -> None:
    """A source tree on PYTHONPATH states its name in another file. Without a name the worker refused every table and drawing."""
    place = tmp_path / folder
    place.mkdir()
    (place / about).write_text("Metadata-Version: 2.1\nName: pados\nVersion: 9.9\n", encoding="utf-8")
    (place / "entry_points.txt").write_text("[pados.knowledge_tools]\npados = x:Y\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    texts = contained_program._metadata()
    assert "Name: pados" in texts["Lib/site-packages/pados-9.9.dist-info/METADATA"]
    assert "x:Y" in texts["Lib/site-packages/pados-9.9.dist-info/entry_points.txt"]
