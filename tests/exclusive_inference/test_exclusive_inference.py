# SPDX-License-Identifier: AGPL-3.0-only
"""Exclusive Inference Mode, against real child processes and a small HTTP stand-in for ``llama-server``."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import psutil
import pytest

from pados.exclusive_inference import control, inventory, session
from pados.exclusive_inference.config import ExclusiveConfig, ExclusiveError, load_config
from pados.exclusive_inference.control import StateStore
from pados.exclusive_inference.inventory import ProcessFact, protection
from pados.runtime_plane.process_start import process_start

INTERPRETER = getattr(sys, "_base_executable", None) or sys.executable
FAKE_SERVER = """
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port, model, context, mode = int(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4]
if mode == "exit":
    raise SystemExit(3)
class Handler(BaseHTTPRequestHandler):
    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        self.reply({"/health": {"status": "loading" if mode == "never" else "ok"},
                    "/v1/models": {"data": [{"id": model}]},
                    "/props": {"model_path": model, "default_generation_settings": {"n_ctx": context},
                               "total_slots": 1}}.get(self.path, {}))
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.reply({"choices": [{"message": {"content": "Because."}}],
                    "timings": {"predicted_per_second": 12.5, "predicted_n": 2, "prompt_per_second": 80.0}})
    def log_message(self, *a): pass
HTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


@pytest.fixture(autouse=True)
def _silent_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "_LOG_LAG_SECONDS", 0.0)  # the stand-in never says where its model is


def _fact(process: psutil.Process, **change: Any) -> ProcessFact:
    fact = ProcessFact(process.pid, process_start(process), process.name(), process.exe(), 10, False, False, None)
    return replace(fact, **change)


@pytest.fixture
def worker() -> Iterator[psutil.Process]:
    child = subprocess.Popen([INTERPRETER, "-c", "import time; time.sleep(120)"])
    try:
        yield psutil.Process(child.pid)
    finally:
        child.kill()
        child.wait(10)


@pytest.fixture
def config(tmp_path: Path) -> ExclusiveConfig:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUF")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return ExclusiveConfig.model_validate({
        "schema": "pados.exclusive-inference.config.v1", "min_available_ram_mib": 0, "ram_margin_mib": 0,
        "runtime": {"executable": INTERPRETER, "model": str(model), "port": port, "context_tokens": 2048,
                    "ready_timeout_seconds": 20}})


def _open(config: ExclusiveConfig, store: StateStore, tmp_path: Path, mode: str = "ok",
          claim: Any = None, **served: Any) -> session.ExclusiveSession:
    script = tmp_path / "fake_server.py"
    script.write_text(FAKE_SERVER, encoding="utf-8")

    def spawn(_argv: list[str], **options: Any) -> subprocess.Popen[bytes]:
        return subprocess.Popen([INTERPRETER, str(script), str(config.runtime.port),
                                 served.get("model", config.runtime.model), str(served.get("context", 2048)), mode],
                                **options)

    return session.ExclusiveSession(config, store, approved_plan_id=session.plan(config, store).plan_id, spawn=spawn,
                                    claim=claim or (lambda begin: begin()))


def _permit(monkeypatch: pytest.MonkeyPatch, *facts: ProcessFact) -> None:
    monkeypatch.setattr(inventory, "permitted", lambda _facts, _suspend: facts)


def test_a_session_pauses_measures_and_puts_everything_back(
        config: ExclusiveConfig, worker: psutil.Process, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = StateStore(tmp_path / "state")
    _permit(monkeypatch, _fact(worker))
    opened = _open(config, store, tmp_path)
    with opened as running:
        assert worker.status() == psutil.STATUS_STOPPED
        recorded = store.load()
        assert recorded is not None and recorded.paused[0].outcome == "PAUSED"
        server = psutil.Process(recorded.server_pid)
        measured = session.measure(running)
        assert measured["ok"] is True and measured["generated_tokens_per_second"] == 12.5
    assert _runs_again(worker) and not server.is_running()
    assert store.load() is None and opened.receipt["restored"] is True
    receipts = list(store.directory.glob("receipt-*.json"))
    assert json.loads(receipts[0].read_text(encoding="utf-8"))["paused"][0]["outcome"] == "RESUMED"


def _runs_again(process: psutil.Process) -> bool:
    """A signal is delivered when the process is next scheduled, so its state can lag behind for a moment."""
    until = time.monotonic() + 5
    while process.status() == psutil.STATUS_STOPPED:
        if time.monotonic() > until:
            return False
        time.sleep(0.01)
    return True


def test_a_pause_that_has_not_shown_yet_is_still_taken_back(worker: psutil.Process, monkeypatch: pytest.MonkeyPatch) -> None:
    item = control._pause(control.Paused(worker.pid, process_start(worker), worker.name(), worker.exe(), "INTENDED"))
    assert item.outcome == "PAUSED"
    with monkeypatch.context() as early:  # the state the system still reports right after the pause
        early.setattr(psutil.Process, "status", lambda _self: psutil.STATUS_RUNNING)
        assert control._resume(item).outcome == "RESUMED"
    assert _runs_again(worker)


@pytest.mark.parametrize(("mode", "served", "code"), [
    ("exit", {}, "RUNTIME_EXITED_BEFORE_READY"), ("never", {}, "RUNTIME_READY_TIMEOUT"),
    ("ok", {"model": "/other/model.gguf"}, "RUNTIME_SERVES_ANOTHER_MODEL"),
    ("ok", {"context": 512}, "RUNTIME_CONTEXT_MISMATCH")])
def test_every_failed_start_still_restores(config: ExclusiveConfig, worker: psutil.Process, tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch, mode: str, served: dict[str, Any],
                                           code: str) -> None:
    store = StateStore(tmp_path / "state")
    _permit(monkeypatch, _fact(worker))
    config = config.model_copy(update={"runtime": config.runtime.model_copy(update={"ready_timeout_seconds": 3})})
    opened = _open(config, store, tmp_path, mode, **served)
    with pytest.raises(ExclusiveError, match=f"^{code}$"), opened:
        raise AssertionError("never ready")
    assert _runs_again(worker) and store.load() is None
    assert opened.receipt["failure"] == code and opened.receipt["restored"] is True


def test_an_error_inside_the_session_restores(config: ExclusiveConfig, worker: psutil.Process, tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    store = StateStore(tmp_path / "state")
    _permit(monkeypatch, _fact(worker))
    with pytest.raises(KeyboardInterrupt), _open(config, store, tmp_path):
        raise KeyboardInterrupt
    assert _runs_again(worker) and store.load() is None


def test_too_little_memory_never_starts_the_model(config: ExclusiveConfig, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state")
    config = config.model_copy(update={"min_available_ram_mib": 1_000_000})
    opened = _open(config, store, tmp_path)
    with pytest.raises(ExclusiveError, match="^INSUFFICIENT_RAM$"), opened:
        raise AssertionError("never started")
    assert opened.receipt["server"] == "NOT_STARTED"


def test_a_model_that_does_not_fit_is_refused_and_everything_resumes(
        config: ExclusiveConfig, worker: psutil.Process, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = StateStore(tmp_path / "state")
    _permit(monkeypatch, _fact(worker))
    opened = _open(config.model_copy(update={"ram_margin_mib": 1_000_000}), store, tmp_path)
    with pytest.raises(ExclusiveError, match="^MODEL_DOES_NOT_FIT$"), opened:
        raise AssertionError("never started")
    assert _runs_again(worker) and opened.receipt["server"] == "NOT_STARTED"
    assert opened.receipt["memory_estimate"]["fits"] is False and opened.receipt["restored"] is True


def test_a_crashed_session_is_restored_from_its_record(worker: psutil.Process, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state")
    state = control.pause_all(store, store.begin(), [_fact(worker)])
    with pytest.raises(ExclusiveError, match="^EXCLUSIVE_SESSION_ACTIVE$"):
        store.begin()
    with pytest.raises(ExclusiveError, match="^EXCLUSIVE_SESSION_RUNNING$"):
        session.recover(store)  # its owner (this process) is alive
    store.save(replace(state, owner_created=1.0))  # the owner died; its pid belongs to someone else now
    assert session.recover(store)["status"] == "RESTORED"
    assert _runs_again(worker) and store.load() is None


def test_a_crash_between_intent_and_pause_is_recoverable(worker: psutil.Process, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state")
    fact = _fact(worker)
    intended = control.Paused(fact.pid, fact.created, fact.name, str(fact.executable), "INTENDED")
    store.save(replace(store.begin(), paused=(intended,), owner_created=1.0))
    worker.suspend()
    assert session.recover(store)["paused"][0]["outcome"] == "RESUMED"
    assert worker.status() != psutil.STATUS_STOPPED


def test_a_reused_pid_is_never_touched(worker: psutil.Process, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state")
    state = control.pause_all(store, store.begin(), [_fact(worker, created=process_start(worker) - 60)])
    assert state.paused[0].outcome == "GONE" and worker.status() != psutil.STATUS_STOPPED
    stopped = control.stop_server(replace(state, server_pid=worker.pid, server_created=process_start(worker) - 60))
    assert stopped == "ALREADY_GONE" and worker.is_running()


def test_what_someone_else_paused_stays_paused(worker: psutil.Process, tmp_path: Path) -> None:
    worker.suspend()
    store = StateStore(tmp_path / "state")
    state = control.pause_all(store, store.begin(), [_fact(worker)])
    control.restore(store, state)
    assert state.paused[0].outcome == "ALREADY_PAUSED" and worker.status() == psutil.STATUS_STOPPED
    worker.resume()


def test_a_protected_process_is_refused_even_if_handed_over(worker: psutil.Process, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state")
    with pytest.raises(ExclusiveError, match="^SUSPEND_TARGET_PROTECTED$"):
        control.pause_all(store, store.begin(), [_fact(worker, protection="OTHER_ACCOUNT")])
    assert worker.status() != psutil.STATUS_STOPPED


def test_an_unreadable_record_is_never_treated_as_idle(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    store.path.write_text("{", encoding="utf-8")
    with pytest.raises(ExclusiveError, match="^EXCLUSIVE_STATE_UNREADABLE$"):
        session.recover(store)


def test_a_changed_plan_needs_a_new_approval(config: ExclusiveConfig, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state")
    opened = _open(config, store, tmp_path)
    opened.config = config.model_copy(update={"unload_ollama": True})
    with pytest.raises(ExclusiveError, match="^PLAN_NOT_APPROVED$"), opened:
        raise AssertionError("not approved")
    assert store.load() is None


@pytest.mark.parametrize(("change", "reason"), [
    ({}, None), ({"name": "MsMpEng.exe"}, "PROTECTED_PROGRAM"), ({"name": "claude.exe"}, "PROTECTED_PROGRAM"),
    ({"pid": 4}, "PROTECTED_PROGRAM"), ({"pid": 50}, "PADOS_OWN_PROCESS"), ({"exe": None}, "UNIDENTIFIED"),
    ({"create_time": None}, "UNIDENTIFIED"), ({"username": "other"}, "OTHER_ACCOUNT"),
    ({"username": None}, "OTHER_ACCOUNT")])
def test_protection(change: dict[str, Any], reason: str | None) -> None:
    facts = {"pid": 900, "name": "player.exe", "exe": "C:\\Apps\\player.exe", "username": "me", "create_time": 1.0}
    assert protection({**facts, **change}, family=frozenset({50}), user="me", environment={}) == reason


@pytest.mark.skipif(sys.platform != "win32", reason="Windows system directory")
def test_programs_of_the_operating_system_are_protected() -> None:
    root = os.environ["SYSTEMROOT"]
    facts = {"pid": 900, "name": "odd.exe", "exe": f"{root.upper()}\\System32\\odd.exe", "username": "me", "create_time": 1.0}
    assert protection(facts, family=frozenset(), user="me") == "OPERATING_SYSTEM"


def test_only_the_exact_listed_path_is_permitted(worker: psutil.Process) -> None:
    fact = _fact(worker)
    assert inventory.permitted([fact], [str(fact.executable)]) == (fact,)
    assert inventory.permitted([fact], [str(Path(str(fact.executable)).parent / "other.exe")]) == ()
    assert inventory.permitted([replace(fact, protection="PROTECTED_PROGRAM")], [str(fact.executable)]) == ()


@pytest.mark.parametrize(("change", "code"), [
    ({"suspend": ["player.exe"]}, "SUSPEND_ENTRY_NOT_A_FULL_PATH"),
    ({"suspend": [str(Path(sys.executable).parent / "claude.exe")]}, "SUSPEND_ENTRY_PROTECTED"),
    ({"ollama_endpoint": "http://10.0.0.5:11434"}, "OLLAMA_ENDPOINT_NOT_LOOPBACK"),
    ({"extra_flags": ["--host", "0.0.0.0"]}, "EXCLUSIVE_CONFIG_INVALID")])
def test_a_bad_configuration_is_refused(config: ExclusiveConfig, tmp_path: Path, change: dict[str, Any],
                                        code: str) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({**config.model_dump(mode="json", by_alias=True), **change}), encoding="utf-8")
    with pytest.raises(ExclusiveError, match=f"^{code}$"):
        load_config(path)


def test_the_server_is_loopback_only_and_gets_no_secret(config: ExclusiveConfig, tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    command = config.runtime.command()
    assert command[command.index("--host") + 1] == "127.0.0.1"
    monkeypatch.setenv("PADOS_CONTROL_API_TOKEN", "synthetic-value")
    seen: dict[str, str] = {}
    opened = _open(config, StateStore(tmp_path / "state"), tmp_path)
    inner = opened._spawn

    def spawn(argv: list[str], **options: Any) -> Any:
        seen.update(options["env"])
        return inner(argv, **options)

    opened._spawn = spawn  # type: ignore[assignment]
    with opened:
        time.sleep(0)
    assert seen and "PADOS_CONTROL_API_TOKEN" not in seen


def test_an_interruption_while_pausing_resumes_what_was_already_paused(
        config: ExclusiveConfig, worker: psutil.Process, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review finding: the first program is paused, then Ctrl+C arrives before pausing is done."""
    store = StateStore(tmp_path / "state")
    second = _fact(worker, pid=worker.pid + 1_000_000)
    _permit(monkeypatch, _fact(worker), second)
    pause = control._pause

    def interrupted(item: control.Paused) -> control.Paused:
        if item.pid == second.pid:
            raise KeyboardInterrupt
        return pause(item)

    monkeypatch.setattr(control, "_pause", interrupted)
    with pytest.raises(KeyboardInterrupt), _open(config, store, tmp_path):
        raise AssertionError("never started")
    assert _runs_again(worker) and store.load() is None


def test_a_server_whose_pid_was_never_recorded_is_still_ended(
        config: ExclusiveConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = StateStore(tmp_path / "state")
    opened = _open(config, store, tmp_path)
    save = store.save

    def failing(state: control.SessionState) -> control.SessionState:
        if state.server_pid is not None:
            monkeypatch.setattr(store, "save", save)
            raise OSError("disk full")
        return save(state)

    monkeypatch.setattr(store, "save", failing)
    with pytest.raises(OSError, match="disk full"), opened:
        raise AssertionError("never ready")
    assert opened._server is not None and opened._server.poll() is not None


def test_a_process_that_cannot_be_inspected_is_not_reported_as_gone(
        worker: psutil.Process, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = StateStore(tmp_path / "state")
    state = control.pause_all(store, store.begin(), [_fact(worker)])

    def denied(_pid: int, _created: float) -> None:
        raise psutil.AccessDenied

    with monkeypatch.context() as patch:
        patch.setattr(control, "_same", denied)
        state, _, complete = control.restore(store, state)
    assert not complete and state.paused[0].outcome == "RESUME_FAILED" and store.load() is not None
    assert control.restore(store, state)[2] is True and worker.status() != psutil.STATUS_STOPPED


def test_a_second_interrupt_while_stopping_still_resumes(
        worker: psutil.Process, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = StateStore(tmp_path / "state")
    state = control.pause_all(store, store.begin(), [_fact(worker)])

    def interrupted(_state: control.SessionState) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr(control, "stop_server", interrupted)
    with pytest.raises(KeyboardInterrupt):
        control.restore(store, state)
    assert _runs_again(worker) and store.load() is not None


def test_a_forced_restore_is_not_undone_by_the_old_session(config: ExclusiveConfig, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state")
    opened = _open(config, store, tmp_path)
    with opened:
        assert session.recover(store, force=True)["status"] == "RESTORED"
        newer = store.begin()
    assert store.load() == newer and opened.receipt["failure"] == "SESSION_RESTORED_ELSEWHERE"


@pytest.mark.skipif(sys.platform != "win32", reason="Job Objects are a Windows kernel feature")
def test_the_server_dies_with_a_killed_session() -> None:
    code = ("import subprocess,sys,time\nfrom pados.execution.windows_job import EndsWithParent\n"
            "j=EndsWithParent()\np=subprocess.Popen([sys.argv[1],'-c','import time; time.sleep(60)'],creationflags=4)\n"
            "j.adopt(p.pid)\nprint(p.pid,flush=True)\ntime.sleep(60)")
    owner = subprocess.Popen([sys.executable, "-c", code, INTERPRETER], stdout=subprocess.PIPE)
    try:
        assert owner.stdout is not None
        server = psutil.Process(int(owner.stdout.readline()))
        assert server.is_running()
    finally:
        for child in psutil.Process(owner.pid).children(recursive=True):
            if child.name().lower().startswith("python") and child.pid != server.pid:
                child.kill()  # the venv launcher runs the real interpreter as its child
        owner.kill()
        owner.wait(10)
    server.wait(10)


@pytest.mark.parametrize("name", ["python3.12.exe", "cursor.exe", "Code - Insiders.exe", "MemCompression"])
def test_more_names_are_protected(name: str) -> None:
    facts = {"pid": 900, "name": name, "exe": f"C:\\Apps\\{name}", "username": "me", "create_time": 1.0}
    assert protection(facts, family=frozenset(), user="me", environment={}) == "PROTECTED_PROGRAM"


def test_a_session_is_refused_while_a_measurement_runs_and_changes_nothing(
        config: ExclusiveConfig, worker: psutil.Process, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from pados.runtime_plane import capacity
    from pados.runtime_plane.reservations import Demand

    settings: Any = SimpleNamespace(providers_setup_path=str(tmp_path / "providers.json"), local_llm_concurrency=1,
                                    model_queue_length=8, model_queue_wait_seconds=1)
    store = StateStore(tmp_path / "state")
    monkeypatch.setattr(capacity, "session_store", lambda: store)
    _permit(monkeypatch, _fact(worker))
    book = capacity.reservation_book(settings)
    opened = _open(config, store, tmp_path, claim=capacity.session_claim(settings))
    with book.reserve(Demand("ollama-local", "m", "MEASUREMENT", 60.0, exclusive=True)):
        assert capacity.session_obstacle(settings) == "MEASUREMENT_HOLDS_GPU"
        with pytest.raises(ExclusiveError, match="^MEASUREMENT_HOLDS_GPU$"), opened:
            raise AssertionError("never starts")
        assert store.load() is None and worker.status() != psutil.STATUS_STOPPED and len(book.snapshot()) == 1
        assert session.plan(config, store, obstacle="MEASUREMENT_HOLDS_GPU").refusals == ("MEASUREMENT_HOLDS_GPU",)
    assert capacity.session_obstacle(settings) is None
    with opened:  # the measurement ended
        assert capacity.exclusive_session_active()
    book.path.write_text("{", encoding="utf-8")  # nobody knows what runs: refused, and not called a measurement
    assert capacity.session_obstacle(settings) == "RESERVATION_STORE_UNREADABLE"
    with pytest.raises(ExclusiveError, match="^RESERVATION_STORE_UNREADABLE$"):
        capacity.session_claim(settings)(store.begin)
    assert store.load() is None


def test_the_terminal_says_in_both_languages_why_it_waits_for_a_measurement(capsys: pytest.CaptureFixture[str]) -> None:
    from pados.exclusive_inference import cli

    assert cli._refuse(ExclusiveError("MEASUREMENT_HOLDS_GPU")).exit_code == 1
    said = capsys.readouterr().err
    assert "REFUSED MEASUREMENT_HOLDS_GPU" in said and "is being measured" in said and "正在量測" in said
