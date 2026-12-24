# SPDX-License-Identifier: AGPL-3.0-only
"""The second computer of the live device tests: a node in its own process, a model server and a wire that can be cut."""
from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from pados.compute_node.node_setup import JoinCode, ModelServer, NodePlan, init_node
from pados.config import Settings
from pados.control import service as control_service
from pados.work_management import goals, plans, tasks
from pados.work_management.common import load_goal
from pados.work_management.goals import GoalCreate
from pados.work_management.plan_records import goal_plans
from pados.work_management.plans import PlanSubmit
from pados.work_management.tasks import TaskCreate

ROOT = Path(__file__).resolve().parents[2]
MODEL = "small-model"


def wait_for(condition: Callable[[], bool], what: str, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting: {what}"
        time.sleep(0.05)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def approved_run(session: Session, settings: Settings, project_id: str) -> str:
    """Goal, one summary task, plan, approval and start, as the owner does them on the page. Returns the loop."""
    goal = goals.create_goal(session, project_id, GoalCreate(
        objective="Know what the note says", desired_outcomes=["A summary"], success_criteria=["It is short"],
        idempotency_key=f"g-{uuid4()}"))
    ids = project_id, goal.root_id
    goals.confirm_goal(session, *ids, goals.goal_view(load_goal(session, *ids))["content_hash"])
    tasks.create_task(session, *ids, TaskCreate(title="Summarize the note", work_kind="SUMMARIZE",
                                                idempotency_key=f"t-{uuid4()}"))
    digest = plans.preview(session, *ids, model_ready=True)["digest"]
    plan_id = str(plans.submit(session, *ids, PlanSubmit(expected_digest=digest, idempotency_key="p"),
                               scope_version=0, model_ready=True, settings=settings)["plan_id"])
    lineage = load_goal(session, *ids)
    approval = plans.plan_view(lineage, goal_plans(session, lineage)[0])["approval"]
    control_service.decide_approval(session, approval["id"], version=approval["version"], status="APPROVED",
                                    reason="", idempotency_key=f"ok-{uuid4()}")
    return str(plans.start(session, *ids, plan_id, settings=settings)["loop_id"])


@dataclass
class ModelStandIn:
    """An OpenAI-compatible server whose answer can be held back."""

    calls: int = 0
    hold: threading.Event = field(default_factory=threading.Event)
    port: int = 0
    answer: str = "A short summary."

    @contextlib.contextmanager
    def running(self) -> Iterator[ModelStandIn]:
        stand_in = self
        self.hold.set()

        class Handler(BaseHTTPRequestHandler):
            def _json(self, body: object) -> None:
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._json({"data": [{"id": MODEL}]})

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["content-length"]))
                stand_in.calls += 1
                stand_in.hold.wait(60)
                with contextlib.suppress(OSError):  # the node may be gone by now
                    self._json({"choices": [{"message": {"content": stand_in.answer}}],
                                "usage": {"prompt_tokens": 11, "completion_tokens": 4}})

            def log_message(self, format: str, *args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield self
        finally:
            self.hold.set()
            server.shutdown()
            server.server_close()


class Wire:
    """A TCP forwarder in front of the node. ``cut`` ends every connection and refuses new ones; TLS stays end to end."""

    def __init__(self, target: int) -> None:
        self.target, self.port, self.cut_off = target, free_port(), False
        self._open: list[socket.socket] = []
        self._listener = socket.create_server(("127.0.0.1", self.port))
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                near, _ = self._listener.accept()
            except OSError:
                return
            try:
                if self.cut_off:
                    raise OSError
                far = socket.create_connection(("127.0.0.1", self.target), timeout=2)
            except OSError:
                near.close()
                continue
            self._open += [near, far]
            for source, sink in ((near, far), (far, near)):
                threading.Thread(target=self._pump, args=(source, sink), daemon=True).start()

    @staticmethod
    def _pump(source: socket.socket, sink: socket.socket) -> None:
        with contextlib.suppress(OSError):
            while data := source.recv(65536):
                sink.sendall(data)
        for one in (source, sink):
            with contextlib.suppress(OSError):
                one.shutdown(socket.SHUT_RDWR)

    def cut(self) -> None:
        self.cut_off = True
        for one in self._open:
            with contextlib.suppress(OSError):
                one.shutdown(socket.SHUT_RDWR)
        self._open.clear()

    def mend(self) -> None:
        self.cut_off = False

    def close(self) -> None:
        self.cut()
        self._listener.close()


class SecondComputer:
    """``pados node serve`` in a process of its own, with TLS, on a loopback port."""

    def __init__(self, folder: Path, model_port: int) -> None:
        self.folder, self.port = folder, free_port()
        plan = NodePlan("Second computer", "127.0.0.1", self.port, False,
                        (ModelServer("openai-local", "openai_compatible", f"http://127.0.0.1:{model_port}"),))
        self.config, self.code = init_node(folder, plan, now=lambda: "2026-12-24T00:00:00+00:00")
        self.process: subprocess.Popen[bytes] | None = None

    def behind(self, wire: Wire) -> JoinCode:
        return self.code.model_copy(update={"endpoint": f"https://127.0.0.1:{wire.port}"})

    def start(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PADOS_ENV": "test"}
        # The interpreter itself: the launcher of a Windows venv would survive its own kill with a child.
        self.process = subprocess.Popen(
            [sys.executable, "-c", "from pados.cli.node import node_app; node_app()", "serve", "--config",
             str(self.folder / "node.json")], cwd=self.folder, env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)

        def listening() -> bool:
            assert self.process is not None and self.process.poll() is None, "the node process ended"
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", self.port), timeout=1):
                return True
            return False

        wait_for(listening, "the node to listen", 60)

    def kill(self) -> None:
        if self.process is None or self.process.poll() is not None:
            return
        if sys.platform == "win32":  # a venv's python.exe starts the real interpreter as a child: end that tree only
            subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"], check=False, capture_output=True)
        else:
            self.process.kill()
        self.process.wait(10)
