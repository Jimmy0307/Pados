# SPDX-License-Identifier: AGPL-3.0-only
"""Stopping PADOS while files are being imported: nothing waits for the queue, and no import keeps the process alive."""
from __future__ import annotations

import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from pados.config import get_settings
from pados.project_knowledge.background import WorkerPool, knowledge_lifespan
from pados.project_knowledge.routes import register_knowledge_routes
from pados.project_knowledge.service import WORKERS, KnowledgeService


class Held(KnowledgeService):
    """Each job runs until it is released."""

    def __init__(self) -> None:
        super().__init__(get_settings())
        self.release, self.begun = threading.Event(), []  # type: ignore[var-annotated]

    def _run(self, project: UUID, identity: UUID) -> None:
        self.begun.append(identity)
        self.release.wait(30)
        with self._lock:
            self._active.discard(identity)


def _until(check: object, seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while not check():  # type: ignore[operator]
        assert time.monotonic() < deadline
        time.sleep(0.01)


@pytest.fixture
def held() -> Held:
    service = Held()
    for _ in range(WORKERS + 3):
        service._submit(uuid4(), uuid4())
    _until(lambda: len(service.begun) == WORKERS)
    return service


def test_stopping_drops_the_queue_and_does_not_wait(held: Held) -> None:
    started = time.monotonic()
    held.stop()
    assert time.monotonic() - started < 1
    # Dropped jobs are no longer "running here", so mark_interrupted may report them.
    assert held._running() == set(held.begun)
    held.release.set()
    _until(lambda: held._running() == set())
    time.sleep(0.1)
    assert len(held.begun) == WORKERS


def test_close_still_waits_for_every_job(held: Held) -> None:
    threading.Timer(0.2, held.release.set).start()
    held.close()
    assert len(held.begun) == WORKERS + 3 and held._running() == set()
    held.close()  # nothing left to wait for


def test_the_server_stops_its_imports_when_it_shuts_down(held: Held) -> None:
    app = FastAPI(lifespan=knowledge_lifespan(None))
    register_knowledge_routes(app, get_settings(), control_auth=Depends(lambda: None), service=held)
    started = time.monotonic()
    with TestClient(app):
        assert len(held._running()) == WORKERS + 3
    assert time.monotonic() - started < 5 and held._running() == set(held.begun)
    held.release.set()


def test_the_application_uses_that_lifespan(monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.api.app import create_app

    stopped: list[bool] = []
    monkeypatch.setattr(KnowledgeService, "stop", lambda _self: stopped.append(True))
    with TestClient(create_app()):
        assert stopped == []
    assert stopped == [True]


def test_a_job_that_fails_does_not_end_its_thread() -> None:
    pool, seen = WorkerPool(1, "pados-test"), []

    def broken() -> None:
        raise ValueError("no")

    pool.submit(broken)
    pool.submit(seen.append, 1)
    pool.close()
    assert seen == [1]


def test_a_running_import_does_not_keep_the_process_alive(tmp_path: Path) -> None:
    script = tmp_path / "server.py"
    script.write_text(textwrap.dedent("""
        import threading, time
        from uuid import uuid4
        from pados.config import get_settings
        from pados.project_knowledge.service import KnowledgeService

        begun = threading.Event()

        class Long(KnowledgeService):
            def _run(self, project, identity):
                begun.set()
                time.sleep(600)

        service = Long(get_settings())
        for _ in range(4):
            service._submit(uuid4(), uuid4())
        assert begun.wait(10)
        service.stop()
        print("stopped", flush=True)
    """), encoding="utf-8")
    done = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60, check=False)  # noqa: S603
    assert (done.returncode, done.stdout.strip()) == (0, "stopped"), done.stderr
