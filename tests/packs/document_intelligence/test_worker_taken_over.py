# SPDX-License-Identifier: AGPL-3.0-only
"""A model worker that was taken over: what it says and holds open must not cost PADOS memory, time or a wrong answer."""
from __future__ import annotations

import hashlib
import os
import signal
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import psutil
import pytest

from pados.packs.document_intelligence.local_models import LocalModelError
from pados.packs.document_intelligence.model_pin import ModelFile, ModelPin, ModelRole
from pados.packs.document_intelligence.model_worker import SubprocessModelBackend

LINUX = sys.platform.startswith("linux")
HOSTILE = r'''
import json, os, sys, time
mode, note = sys.argv[1:3]
def say(text):
    sys.stdout.write(text + "\n"); sys.stdout.flush()
def answer(number, value=1.0):
    return json.dumps({"n": number, "ok": True, "result": [[value] + [1.0] * 7]})
say(json.dumps({"n": 0, "ok": True, "result": {"status": "READY", "pid": os.getpid()}}))
if mode == "holds":  # a process outside the group of the worker keeps both pipes
    if os.fork() == 0:
        os.setsid()
        if os.fork() == 0:
            open(note, "w").write(str(os.getpid())); time.sleep(60)
        os._exit(0)
    os.wait()
if mode == "unasked":
    time.sleep(0.5)
    while True: say("x" * (8 * 1024 * 1024))
if mode == "deaf": time.sleep(60)
for number, line in enumerate(sys.stdin, start=1):
    if mode == "deep": say("[" * 2000000)
    elif mode == "bytes": sys.stdout.buffer.write(b"\xff\xfe\n"); sys.stdout.buffer.flush()
    elif mode == "late": say(answer(number - 1))
    elif mode == "unnumbered": say(json.dumps({"ok": True, "result": [[1.0] * 8]}))
    elif mode == "twice": sys.stdout.write(answer(number) + "\n" + answer(number + 1, 9.0) + "\n"); sys.stdout.flush()
    else: say(answer(number))
'''
Make = Callable[[str], SubprocessModelBackend]


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Make]:
    folder = tmp_path / "model"
    folder.mkdir()
    (folder / "model.onnx").write_bytes(b"weights")
    pin = ModelPin(pin_id="taken-over", role=ModelRole.EMBEDDING, engine="fastembed", model_name="t/m", source_repo="t/m",
                   revision="d" * 40, license_spdx="MIT", dimension=8, max_batch=4, max_input_chars=512, timeout_seconds=20.0,
                   threads=1, max_ram_mb=256,
                   files=(ModelFile(path="model.onnx", sha256=hashlib.sha256(b"weights").hexdigest(), size=7),))
    script, made = tmp_path / "hostile.py", []
    script.write_text(HOSTILE, encoding="utf-8")

    def build(mode: str) -> SubprocessModelBackend:
        command = [sys.executable, "-I", str(script), mode, str(tmp_path / "note")]
        monkeypatch.setattr(SubprocessModelBackend, "_command", lambda *_: command)
        if LINUX:  # this program does not limit itself
            monkeypatch.setattr(SubprocessModelBackend, "_confirm_isolation", lambda *_: None)
        made.append(SubprocessModelBackend(pin, folder, engine="hashing-test-engine", deadline=5.0))
        return made[-1]

    yield build
    for backend in made:
        backend.close()


def _refused(backend: SubprocessModelBackend, texts: list[str]) -> str:
    with pytest.raises(LocalModelError) as told:
        backend.embed(texts, batch_size=len(texts))
    return str(told.value.code)


@pytest.mark.parametrize("mode", ["deep", "bytes", "late", "unnumbered"])
def test_an_answer_that_is_none_is_a_closed_code(make: Make, mode: str) -> None:
    backend = make(mode)
    assert _refused(backend, ["a"]) == "MODEL_WORKER_PROTOCOL_INVALID" and backend.worker_pid is None


def test_a_second_answer_is_never_the_one_of_the_next_text(make: Make) -> None:
    backend = make("twice")
    assert backend.embed(["a"], batch_size=1) == [[1.0] * 8]
    try:
        assert backend.embed(["b"], batch_size=1) == [[1.0] * 8]  # of a new worker
    except LocalModelError as exc:
        assert exc.code == "MODEL_WORKER_PROTOCOL_INVALID"


def test_what_nobody_asked_for_ends_the_worker_and_is_not_kept(make: Make) -> None:
    backend, process = make("unasked"), psutil.Process()
    before, pid = process.memory_info().rss, backend.worker_pid
    assert pid is not None
    until = time.monotonic() + 15
    while psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE and time.monotonic() < until:
        time.sleep(0.05)
    assert time.monotonic() < until, "the worker goes on"
    assert process.memory_info().rss - before < 64 * 1024 * 1024


def test_the_deadline_covers_a_worker_that_does_not_take_its_request(make: Make) -> None:
    backend, started = make("deaf"), time.monotonic()
    assert _refused(backend, ["x" * 4_000_000]) == "LOCAL_MODEL_TIMEOUT"
    assert time.monotonic() - started < 15


def test_the_pipes_and_threads_of_a_worker_go_with_it(make: Make) -> None:
    backend = make("fair")
    assert backend.embed(["a"], batch_size=1)
    pipe = backend._pipe
    assert pipe is not None
    backend.close()
    assert all(stream.closed and not thread.is_alive() for stream, thread in pipe._threads)


@pytest.mark.skipif(not LINUX, reason="on Windows the Job Object ends every process of the worker")
def test_a_process_that_keeps_the_pipes_does_not_keep_pados(make: Make, tmp_path: Path) -> None:
    backend = make("holds")
    assert backend.embed(["a"], batch_size=1)
    holder, started = int((tmp_path / "note").read_text()), time.monotonic()
    try:
        assert psutil.pid_exists(holder)
        backend.close()
        assert time.monotonic() - started < 10
    finally:
        os.kill(holder, signal.SIGKILL)


@pytest.mark.skipif(not LINUX, reason="seccomp")
def test_a_worker_starts_threads_and_no_process() -> None:
    import subprocess

    code = '''
import os, threading
from pados.packs.document_intelligence.worker_isolation import apply_worker_limits
apply_worker_limits(2 * 1024 ** 3)
def tried(call):
    try: call()
    except OSError as exc: return exc.errno
    return 0
found = []
thread = threading.Thread(target=lambda: found.append(1)); thread.start(); thread.join()
print(len(found), tried(os.fork), tried(lambda: os.posix_spawn("/bin/true", ["true"], {})))
'''
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.split() == ["1", "1", "1"]  # a thread; EPERM; EPERM


