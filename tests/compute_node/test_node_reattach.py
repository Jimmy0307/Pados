"""A lost connection, a restarted node and a cancelled job: one job, one definite answer."""
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from node_support import DEV_MODEL_ID, ENDPOINT, PROJECT, Node, auth, make_node, node_config, resolver
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from pados.compute_node.attachment import CANCELLED
from pados.compute_node.backends import DeterministicBackend
from pados.compute_node.dispatch import DispatchState, DispatchStore, TrackedDispatch, new_dispatch, stable_request_id
from pados.compute_node.failures import NodeExecutionError
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.provider import LocalInferenceProvider, NodeExecution, RouteIntent
from pados.compute_node.service import NodeRuntime, create_node_app
from pados.enterprise.classification import DataClassification
from pados.operability.database_away import DATABASE_UNAVAILABLE

SECRET_TEXT = "the text of the work stays off the disk"
REQUEST = {"work_package_id": "w", "run_id": "r", "capability": "LOCAL_INFERENCE", "model_id": DEV_MODEL_ID,
           "classification": "INTERNAL", "inputs": [{"messages": [{"role": "user", "content": SECRET_TEXT}]}],
           "output_path": "out.txt"}


class FlakyClient:
    """The test client with a wire that can be cut: before the request arrives, or after it (the answer is lost)."""

    def __init__(self, node: Node, cut: Callable[[str, str], str | None]) -> None:
        self.node, self.cut = node, cut

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        kwargs.pop("timeout", None)
        where = self.cut(method, path)
        if where == "before":
            raise httpx.ConnectError("cut")
        response = self.node.client.request(method, path, **kwargs)
        if where == "after":
            raise httpx.ReadError("cut")
        return response

    def close(self) -> None:
        pass


def _execute(node: Node, tmp_path: Path, cut: Callable[[str, str], str | None], *, reattach: float = 5.0,
             allowed: Callable[..., object] = lambda *_: None, **options: Any) -> NodeExecution:
    provider = LocalInferenceProvider(node.registry(tmp_path), resolver=resolver(), poll_interval=0.01,
                                      http=lambda _: FlakyClient(node, cut), reattach_seconds=reattach,
                                      allowed=allowed)
    route = provider.route(RouteIntent(NodeCapability.LOCAL_INFERENCE, DataClassification.INTERNAL, PROJECT))
    return provider.execute(route, run_id="r", work_package_id="w", inputs=REQUEST["inputs"], output_path="out.txt",
                            allowed_paths=("out.txt",), timeout_seconds=5, **options)


def _cut_first(path_prefix: str, where: str, times: int) -> Callable[[str, str], str | None]:
    left = [times]

    def cut(method: str, path: str) -> str | None:
        if path.startswith(path_prefix) and left[0] > 0:
            left[0] -= 1
            return where
        return None

    return cut


@pytest.mark.parametrize(("path", "where"), [("/execute", "before"), ("/execute", "after"), ("/jobs", "before"),
                                             ("/artifacts", "before")])
def test_a_cut_connection_gives_the_result_of_the_one_job(node: Node, tmp_path: Path, path: str, where: str) -> None:
    execution = _execute(node, tmp_path, _cut_first(path, where, 3), request_id="work:1")
    assert execution.artifact_bytes and execution.receipt["request_id"] == "work:1"
    assert len(node.runtime.jobs._jobs) == 1  # sent several times, run once


def test_without_an_answer_in_the_window_the_job_fails_with_a_code(node: Node, tmp_path: Path) -> None:
    with pytest.raises(NodeExecutionError) as failed:
        _execute(node, tmp_path, _cut_first("/execute", "before", 10_000), reattach=0.2, request_id="work:1")
    assert failed.value.code == "NODE_OFFLINE"
    assert failed.value.failure is not None and failed.value.failure["terminal_state"] == "ADMISSION_UNKNOWN"


def test_the_owner_sees_the_wait_and_can_cancel_it(node: Node, tmp_path: Path) -> None:
    store = DispatchStore(tmp_path / "pados-state")
    seen: list[DispatchState] = []
    watch = TrackedDispatch(store, new_dispatch(work_id="j", request_id="work:1", node_id=node.node_id, node_name="n",
                                                model_id=DEV_MODEL_ID, project_id=PROJECT),
                            cancelled=lambda: watch.item.state is DispatchState.WAITING_DEVICE)

    def cut(method: str, path: str) -> str | None:
        stored = store.load("work:1")
        seen.append(stored.state if stored else DispatchState.FAILED)
        return "before" if path.startswith("/execute") else None

    with pytest.raises(NodeExecutionError, match=CANCELLED):
        _execute(node, tmp_path, cut, request_id="work:1", watch=watch)
    waiting = store.load("work:1")
    assert waiting is not None and waiting.state is DispatchState.WAITING_DEVICE and waiting.waiting_since
    assert DispatchState.SENDING in seen  # recorded before the first send


class _Held(DeterministicBackend):
    def __init__(self) -> None:
        super().__init__()
        self.entered, self.release = threading.Event(), threading.Event()

    def run(self, *args: Any, **kwargs: Any) -> Any:
        self.entered.set()
        self.release.wait(10)
        return super().run(*args, **kwargs)


def _restarted(tmp_path: Path) -> Node:
    runtime = NodeRuntime(node_config(tmp_path), resolver=resolver())
    return Node(runtime, TestClient(create_node_app(runtime), base_url=ENDPOINT))


def test_a_restarted_node_answers_with_the_earlier_result(tmp_path: Path) -> None:
    first = make_node(tmp_path)
    done = _execute(first, tmp_path, lambda *_: None, request_id="work:1")
    first.runtime.jobs.shutdown()
    second = _restarted(tmp_path)
    again = _execute(second, tmp_path, lambda *_: None, request_id="work:1")
    assert again.record == done.record and again.artifact_bytes == done.artifact_bytes
    assert not second.runtime.jobs._jobs  # answered from the journal, nothing ran again
    second.runtime.jobs.shutdown()


def test_a_job_open_at_the_restart_is_interrupted_and_is_not_run_again(tmp_path: Path) -> None:
    held = _Held()
    runtime = NodeRuntime(node_config(tmp_path), resolver=resolver(), backends={"deterministic": held})
    client = TestClient(create_node_app(runtime), base_url=ENDPOINT)
    body = {**REQUEST, "request_id": "work:2"}
    job_id = client.post("/execute", json=body, headers=auth()).json()["job_id"]
    assert held.entered.wait(5)
    second = _restarted(tmp_path)  # the first process is gone as far as the journal can tell
    record = second.client.post("/execute", json=body, headers=auth()).json()
    assert (record["job_id"], record["state"], record["error_code"]) == (job_id, "INTERRUPTED", "NODE_RESTARTED")
    assert second.client.get(f"/jobs/{job_id}", headers=auth()).json() == record
    assert second.client.post("/execute", json={**body, "run_id": "other"}, headers=auth()).status_code == 409
    held.release.set()
    runtime.jobs.shutdown()
    second.runtime.jobs.shutdown()


def test_the_journal_never_holds_the_text_of_the_work(tmp_path: Path) -> None:
    node = make_node(tmp_path)
    _execute(node, tmp_path, lambda *_: None, request_id="work:1")
    files = list((tmp_path / "node-state" / "jobs").glob("*.json"))
    assert len(files) == 1 and SECRET_TEXT not in files[0].read_text(encoding="utf-8")
    assert json.loads(files[0].read_text(encoding="utf-8"))["record"]["state"] == "SUCCEEDED"
    node.runtime.jobs.shutdown()


def test_the_same_work_always_has_the_same_request_id() -> None:
    assert stable_request_id("JOB", "a", "b") == stable_request_id("JOB", "a", "b")
    assert stable_request_id("JOB", "a", "b") != stable_request_id("JOB", "ab", "")
    assert len(stable_request_id("WORKER_JOB", "a")) <= 120


def test_a_stranger_is_refused_before_the_body_is_read(node: Node) -> None:
    assert node.client.post("/execute", content=b"x" * 100).status_code == 401
    assert node.client.get("/openapi.json", headers=auth()).status_code == 404
    big = {**auth(), "content-length": str(64 * 1024 * 1024)}
    assert node.client.post("/execute", content=b"{}", headers=big).status_code == 413


class _Away:
    """The answer of the database here: it is away for the first ``times`` questions after ``quiet`` good ones."""

    def __init__(self, times: int, *, quiet: int = 2) -> None:
        self.left, self.quiet, self.asked = times, quiet, 0

    def __call__(self, *_: object) -> bool:
        self.asked += 1
        if self.asked > self.quiet and self.left > 0:
            self.left -= 1
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))
        return False


def _holding(tmp_path: Path, held: _Held) -> Node:
    runtime = NodeRuntime(node_config(tmp_path), resolver=resolver(), backends={"deterministic": held})
    return Node(runtime, TestClient(create_node_app(runtime), base_url=ENDPOINT))


def _watched(tmp_path: Path, node: Node, cancelled: Callable[[], bool]) -> TrackedDispatch:
    item = new_dispatch(work_id="j", request_id="work:1", node_id=node.node_id, node_name="n", model_id=DEV_MODEL_ID,
                        project_id=PROJECT)
    return TrackedDispatch(DispatchStore(tmp_path / "pados-state"), item, cancelled=cancelled)


@pytest.mark.parametrize("asks", ["permission", "cancellation"])
def test_the_database_is_away_for_a_moment_and_the_job_goes_on(tmp_path: Path, asks: str) -> None:
    held, away = _Held(), _Away(3, quiet=0 if asks == "cancellation" else 2)
    node = _holding(tmp_path, held)
    threading.Timer(0.3, held.release.set).start()
    options: dict[str, Any] = {"allowed": away} if asks == "permission" else {"watch": _watched(tmp_path, node, away)}
    execution = _execute(node, tmp_path, lambda *_: None, request_id="work:1", **options)
    assert execution.artifact_bytes and away.left == 0 and len(node.runtime.jobs._jobs) == 1
    node.runtime.jobs.shutdown()


def test_nothing_is_sent_while_the_permission_can_not_be_read(node: Node, tmp_path: Path) -> None:
    sent: list[str] = []

    def wire(method: str, path: str) -> None:
        if path == "/execute":
            sent.append(method)

    with pytest.raises(NodeExecutionError, match=DATABASE_UNAVAILABLE):
        _execute(node, tmp_path, wire, reattach=0.2, request_id="work:1", allowed=_Away(10_000, quiet=0))
    assert sent == [] and not node.runtime.jobs._jobs


def test_a_database_that_stays_away_ends_the_job_on_the_device(tmp_path: Path) -> None:
    held = _Held()
    node = _holding(tmp_path, held)
    with pytest.raises(NodeExecutionError) as failed:
        _execute(node, tmp_path, lambda *_: None, reattach=0.2, request_id="work:1", allowed=_Away(10_000))
    assert failed.value.code == DATABASE_UNAVAILABLE and not failed.value.retryable  # the device may have the work
    job, = node.runtime.jobs._jobs.values()
    held.release.set()
    node.runtime.jobs.shutdown()
    assert job.state == "CANCELLED"
