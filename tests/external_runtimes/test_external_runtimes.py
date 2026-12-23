"""REA and OpenMAIC against local stand-ins: real processes and a real loopback server, not the real products."""
from __future__ import annotations

import gzip
import json
import sys
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError
from pados.external_runtimes.config import OpenMaicRuntime, ReaRuntime, configured
from pados.external_runtimes.providers import ExternalRuntimes, http_json
from pados.mcp_server.data import ProjectFacts

PROJECT = "11111111-1111-4111-8111-111111111111"
FAKE_REA = Path(__file__).resolve().parents[1] / "mcp_gateway" / "servers" / "fake_rea.py"
PYTHON = getattr(sys, "_base_executable", None) or sys.executable
FACTS = ProjectFacts(PROJECT, "P", "ACTIVE", DataClassification.PUBLIC)


def refused(call: Any, *args: Any, **kwargs: Any) -> str:
    with pytest.raises(ExtensionError) as caught:
        call(*args, **kwargs)
    return caught.value.code


def with_rea(tmp_path: Path, **change: Any) -> ExternalRuntimes:
    runtimes = ExternalRuntimes(tmp_path / "ext")
    values = {"command": (PYTHON, "-B", str(FAKE_REA)), "project_ids": (PROJECT,), "expected_version": "6.4.0",
              "configured_at": datetime.now(UTC), **change}
    runtime = configured(ReaRuntime, **values)
    assert isinstance(runtime, ReaRuntime)
    runtimes.settings.set_rea(runtime)
    return runtimes


class _OpenMaic(BaseHTTPRequestHandler):
    goals: list[str] = []

    def _send(self, status: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/api/health":
            self._send(200, {"status": "ok", "version": "1.2.0"})
        else:
            self._send(200, {"jobId": "job-123", "step": "completed", "progress": 100})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).goals.append(body["requirement"])
        self._send(202, {"jobId": "job-123", "step": "queued", "progress": 0})

    def log_message(self, format: str, *args: Any) -> None:
        return None


@pytest.fixture
def endpoint() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OpenMaic)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def with_openmaic(tmp_path: Path, endpoint: str) -> ExternalRuntimes:
    runtimes = ExternalRuntimes(tmp_path / "ext")
    runtime = configured(OpenMaicRuntime, endpoint=endpoint, project_ids=(PROJECT,), configured_at=datetime.now(UTC))
    assert isinstance(runtime, OpenMaicRuntime)
    runtimes.settings.set_openmaic(runtime)
    return runtimes


def test_nothing_configured_is_an_answer_not_a_failure(tmp_path: Path) -> None:
    runtimes = ExternalRuntimes(tmp_path / "ext")
    for name in ("rea", "openmaic"):
        found = runtimes.health(name)  # type: ignore[arg-type]
        assert (found.status.value, found.code) == ("UNAVAILABLE", "RUNTIME_NOT_CONFIGURED")
    assert refused(runtimes.learn, FACTS, "x") == "RUNTIME_NOT_CONFIGURED"


def test_rea_is_checked_and_inspects_a_named_file(tmp_path: Path) -> None:
    runtimes = with_rea(tmp_path)
    found = runtimes.health("rea")
    assert (found.status.value, found.runtime_version) == ("AVAILABLE", "6.4.0")
    file = tmp_path / "app.bin"
    file.write_bytes(b"\x7fELF")
    receipt = runtimes.inspect(FACTS, file)
    assert receipt.accepted_into_loop and receipt.state_after is not None and receipt.state_after.value == "DISCOVERED"
    assert str(file) not in receipt.model_dump_json()
    secret = tmp_path / ".env"
    secret.write_text("x", encoding="utf-8")
    assert runtimes.inspect(FACTS, secret).policy_code == "CREDENTIAL_EXPOSURE"


def test_rea_of_another_version_or_a_missing_one_degrades_only_itself(tmp_path: Path, endpoint: str) -> None:
    runtimes = with_rea(tmp_path, command=(PYTHON, "-B", str(FAKE_REA), "9.9.9"))
    assert runtimes.health("rea").code == "INCOMPATIBLE_VERSION"
    file = tmp_path / "app.bin"
    file.write_bytes(b"x")
    assert not runtimes.inspect(FACTS, file).accepted_into_loop
    with_openmaic(tmp_path, endpoint)
    assert runtimes.health("openmaic").status.value == "AVAILABLE"


def test_projects_levels_and_switches(tmp_path: Path) -> None:
    runtimes = with_rea(tmp_path)
    other = ProjectFacts("22222222-2222-4222-8222-222222222222", "O", "ACTIVE", DataClassification.PUBLIC)
    higher = ProjectFacts(PROJECT, "P", "ACTIVE", DataClassification.INTERNAL)
    assert refused(runtimes.inspect, other, tmp_path / "x") == "RUNTIME_NOT_FOR_THIS_PROJECT"
    assert refused(runtimes.inspect, higher, tmp_path / "x") == "RUNTIME_DATA_LEVEL_TOO_HIGH"
    runtimes.settings.switch("rea", False)
    assert runtimes.health("rea").code == "RUNTIME_DISABLED"
    assert refused(runtimes.settings.switch, "openmaic", True) == "RUNTIME_NOT_CONFIGURED"


def test_a_learning_session_is_created_and_followed(tmp_path: Path, endpoint: str) -> None:
    runtimes = with_openmaic(tmp_path, endpoint)
    created = runtimes.learn(FACTS, "Learn parametric CAD")
    assert created.accepted_into_loop and created.session_ref == "job-123" and "Learn parametric CAD" in _OpenMaic.goals
    receipt, state = runtimes.learning_state(FACTS, "job-123")
    assert receipt.accepted_into_loop and state is not None
    unknown, nothing = runtimes.learning_state(FACTS, "job-999")
    assert not unknown.accepted_into_loop and nothing is None


@pytest.mark.parametrize(("endpoint", "code"), [
    ("http://10.0.0.5:3000", "MCP_SERVER_URL_NEEDS_HTTPS_OR_LOOPBACK"),
    ("https://example.org", "RUNTIME_ENDPOINT_NEEDS_LOOPBACK"),
])
def test_openmaic_must_be_on_this_computer(tmp_path: Path, endpoint: str, code: str) -> None:
    assert refused(with_openmaic, tmp_path, endpoint) == code


def test_openmaic_answers_are_taken_without_compression_only(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    class Handler(_OpenMaic):
        def do_GET(self) -> None:
            asked.append(self.headers["Accept-Encoding"])
            raw = gzip.compress(b'{"status": "ok"}')
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(ValueError, match="RUNTIME_ANSWER_COMPRESSED"):
            http_json("GET", f"http://127.0.0.1:{server.server_address[1]}/api/health", None, 5)
    finally:
        server.shutdown()
        server.server_close()
    assert asked == ["identity"]


def test_rea_from_a_network_place_is_refused(tmp_path: Path) -> None:
    assert refused(with_rea, tmp_path, command=(PYTHON, "\\\\host\\share\\cli.js")) == "MCP_SERVER_COMMAND_NETWORK_PATH"
