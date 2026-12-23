# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance of connections, ClamAV and private documents against the stand-ins of this repository: never LIVE_PASS."""
from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pados.config import Settings
from pados.external_integrations.templates import API_VARIABLE
from tests.compute_node.gateway_support import sim_control
from tests.compute_node.test_provider_routes import OPERATOR, _gateway_body, world  # noqa: F401 - fixture
from tests.external_integrations.integrations_support import ROOT, filled_json, script

services, base, main = script("external_services"), script("external_evidence"), script()


def _context(settings: Settings, api: Any = None, said: list[str] | None = None) -> Any:
    return base.Context(settings, api, lambda: OPERATOR, say=(said if said is not None else []).append,
                        resolve=lambda _host: ("203.0.113.9",))


def _connect(client: TestClient, contract: Path, name: str = "sim-gw") -> None:
    headers = {"X-PADOS-Control-Token": OPERATOR}
    assert client.put(f"/control/providers/{name}", headers=headers, json=_gateway_body(contract, 0)).status_code == 200
    assert client.post(f"/control/providers/{name}/enable", headers=headers,
                       json={"expected_revision": 1}).status_code == 200


def _codes(finding: Any) -> dict[str, str | None]:
    return {item.name: item.code for item in finding.checks if item.status != "PASS"}


# --- connections --------------------------------------------------------------------------------------------------
def test_the_gateway_stand_in_is_only_simulated(world: Any, tmp_path: Path) -> None:  # noqa: F811
    client, port, contract, key = world
    _connect(client, contract)
    args = main._parser().parse_args(["--out", str(tmp_path / "out"), "gateway", "--provider", "sim-gw"])
    document = main.accept(_context(Settings(), client), args)
    assert document["result"] == "SIMULATED_PASS" and document["stand_ins"] == ["STAND_IN_LOOPBACK_ADDRESS"]
    assert [row["status"] for row in document["checks"]] == ["PASS"] * 5
    (written,) = (tmp_path / "out").iterdir()
    text = written.read_text(encoding="utf-8")
    assert json.loads(text) == document and document["commit"] and document["runtime_version"]
    assert not [value for value in (key, OPERATOR, str(contract), contract.name) if value in text]

    sim_control(port, "unavailable")
    down = services.connection(_context(Settings(), client), provider_id="sim-gw", model=None, openai=False)
    assert base.result_of(down) == "FAIL" and _codes(down)["health"] == "GATEWAY_UNAVAILABLE"
    assert _codes(down)["probe_chat"] == "CHECK_DID_NOT_RUN"


def test_connections_that_cannot_be_tested(world: Any) -> None:  # noqa: F811
    client, _port, contract, _key = world
    context = _context(Settings(), client)
    for provider, code in (("nope", "CONNECTION_MISSING"), ("ollama-local", "CONNECTION_IS_NOT_A_GATEWAY_CONTRACT")):
        with pytest.raises(base.NotConfigured, match=code):
            services.connection(context, provider_id=provider, model=None, openai=False)
    _connect(client, contract)
    with pytest.raises(base.NotConfigured, match="OPENAI_CHAT_FORMAT"):
        services.connection(context, provider_id="sim-gw", model=None, openai=True)
    document = json.loads(contract.read_text(encoding="utf-8"))
    contract.write_text(json.dumps({**document, "policy": {"max_classification": "PUBLIC", "execution_enabled": False}}),
                        encoding="utf-8")
    with pytest.raises(base.NotConfigured, match="CHAT_NOT_ENABLED_IN_CONTRACT"):
        services.connection(context, provider_id="sim-gw", model=None, openai=False)
    contract.write_text("{}", encoding="utf-8")
    with pytest.raises(base.Refused):
        services.connection(context, provider_id="sim-gw", model=None, openai=False)


class _OpenAiFormat(BaseHTTPRequestHandler):
    """The two routes of the OpenAI chat format, with the key check. It runs only on this computer."""

    key = "stand-in-" + "value"

    def _answer(self, document: object) -> None:
        allowed = self.headers.get("Authorization") == f"Bearer {self.key}"
        body = json.dumps(document if allowed else {"error": {"code": "invalid_api_key"}}).encode()
        self.send_response(200 if allowed else 401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        self._answer({"object": "list", "data": [{"id": "model-a", "object": "model"}]})

    def do_POST(self) -> None:  # noqa: N802 - stdlib name
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert asked["model"] == "model-a" and asked["messages"]
        self._answer({"model": "model-a", "choices": [{"message": {"role": "assistant", "content": "OK"}}]})

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        return


@pytest.fixture
def openai_port() -> Iterator[int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAiFormat)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield int(server.server_address[1])
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize(("key", "result"), [(_OpenAiFormat.key, "SIMULATED_PASS"), ("wrong-value", "FAIL")])
def test_an_openai_format_stand_in_is_only_simulated(world: Any, openai_port: int, tmp_path: Path,  # noqa: F811
                                                     monkeypatch: pytest.MonkeyPatch, key: str, result: str) -> None:
    monkeypatch.setenv(API_VARIABLE, key)
    document = filled_json("api_provider", "api-contract.json")
    contract = tmp_path / "api.json"
    contract.write_text(json.dumps({**document, "base_url": f"http://127.0.0.1:{openai_port}", "policy": {
        "max_classification": "PUBLIC", "execution_enabled": True}}), encoding="utf-8")
    client = world[0]
    _connect(client, contract, "model-api")
    finding = services.connection(_context(Settings(), client), provider_id="model-api", model="model-a", openai=True)
    assert base.result_of(finding) == result, _codes(finding)


# --- ClamAV -------------------------------------------------------------------------------------------------------
def _clamav(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, version: bytes, detects: bool = True) -> Any:
    program = tmp_path / "clamscan.exe"
    program.touch()
    program.chmod(0o755)

    def run(argv: list[str], **more: Any) -> subprocess.CompletedProcess[bytes]:
        if argv[1] == "--version":
            return subprocess.CompletedProcess(argv, 0, stdout=version)
        return subprocess.CompletedProcess(argv, int(detects and more["input"] == services.eicar()))

    monkeypatch.setattr(subprocess, "run", run)
    settings = Settings(PADOS_KNOWLEDGE_MALWARE_SCANNER=f"clamav:{program}", PADOS_REMOTE_CONFIG="")
    return services.clamav(_context(settings))


def test_a_program_that_is_not_clamav_is_only_simulated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    finding = _clamav(tmp_path, monkeypatch, version=b"stand-in 1.0")
    assert _codes(finding) == {} and finding.stand_ins == ("STAND_IN_PROGRAM_IS_NOT_CLAMAV",)
    assert base.result_of(finding) == "SIMULATED_PASS"


def test_a_scanner_that_misses_the_test_text_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    finding = _clamav(tmp_path, monkeypatch, version=b"ClamAV 1.4.1/27000/Mon", detects=False)
    assert _codes(finding) == {"test_text_is_detected:knowledge": "TEST_TEXT_NOT_DETECTED"}
    assert base.result_of(finding) == "FAIL" and finding.target["versions"] == ["ClamAV 1.4.1/27000/Mon"]


def test_no_scanner_and_a_refused_scanner(tmp_path: Path) -> None:
    with pytest.raises(base.NotConfigured, match="PADOS_KNOWLEDGE_MALWARE_SCANNER"):
        services.clamav(_context(Settings(PADOS_KNOWLEDGE_MALWARE_SCANNER="", PADOS_REMOTE_CONFIG="")))
    with pytest.raises(base.Refused, match="MALWARE_SCANNER_NOT_FOUND"):
        services.clamav(_context(Settings(PADOS_KNOWLEDGE_MALWARE_SCANNER=f"clamav:{tmp_path / 'clamscan'}",
                                          PADOS_REMOTE_CONFIG="")))


def test_the_test_text_is_the_standard_one_and_is_in_no_file() -> None:
    content = services.eicar()
    assert hashlib.sha256(content).hexdigest() == "275a021bbfb6489e54d471899f7db9d1663fc695ec2fe2a2c4538aabf651fd0f"
    source = ROOT / "scripts" / "acceptance" / "external_services.py"
    compiled = compile(source.read_text(encoding="utf-8"), "services", "exec")
    assert content not in source.read_bytes() and content.decode() not in repr(_constants(compiled))


def _constants(code: Any) -> list[Any]:
    return [item for value in code.co_consts for item in (_constants(value) if hasattr(value, "co_consts") else [value])]


# --- private documents --------------------------------------------------------------------------------------------
def _questions(path: Path, *, count: int = 10, expected: str = "a.md") -> Path:
    path.write_text(json.dumps({"questions": [{"question": f"q{n}", "expected": [expected]} for n in range(count)],
                                "unanswerable": ["nothing"]}), encoding="utf-8")
    return path


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    made = tmp_path / "documents"
    (made / "sub").mkdir(parents=True)
    (made / "a.md").write_text("one", encoding="utf-8")
    (made / "sub" / "same.md").write_text("one", encoding="utf-8")
    (made / "tool.exe").write_bytes(b"x")
    return made


URL = "postgresql+psycopg://u@127.0.0.1:1/pados_bench_x"
RANKING = {"rankings": {"hybrid": {"success_at_5": 0.9}}, "similarity": {}, "search_ms_median": 1.0, "import_seconds": 1.0}


def _corpus(folder: Path, questions: Path, monkeypatch: pytest.MonkeyPatch, **changes: Any) -> Any:
    monkeypatch.setattr(services.LocalEmbedder, "unavailable", lambda _self: changes.get("model"))
    monkeypatch.setattr(services, "_measure", lambda *_args: RANKING)
    return services.corpus(_context(Settings()), folder=folder, questions_file=questions,
                           database_url=changes.get("url", URL), min_success=changes.get("minimum", 0.8))


def test_documents_of_this_repository_are_only_simulated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    questions = _questions(tmp_path / "q.json", expected="README.md")
    monkeypatch.setattr(services, "read_documents", lambda _folder: ({"README.md": b""}, {"README.md": "README.md"}, 0))
    finding = _corpus(ROOT / "docs", questions, monkeypatch)
    assert base.result_of(finding) == "SIMULATED_PASS"
    assert finding.stand_ins == ("STAND_IN_DOCUMENTS_OF_THIS_REPOSITORY",)


def test_the_evidence_names_no_document_and_no_question(folder: Path, tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    finding = _corpus(folder, _questions(tmp_path / "q.json", expected="sub/same.md"), monkeypatch)
    text = json.dumps(base.evidence("corpus", *[base.Context(Settings(), None, str).clock()] * 2, finding))
    assert not [value for value in ("same.md", "a.md", "q1", str(folder)) if value in text]
    assert finding.target == {"documents": 1, "files_skipped": 1, "questions": 10}
    assert base.result_of(_corpus(folder, tmp_path / "q.json", monkeypatch, minimum=0.95)) == "FAIL"


def test_a_corpus_run_that_cannot_start(folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good = _questions(tmp_path / "q.json")
    few, other = _questions(tmp_path / "few.json", count=9), _questions(tmp_path / "other.json", expected="gone.md")
    for questions, changes, code in (
            (few, {}, "NEEDS_10"), (other, {}, "EXPECTED_FILE_NOT_IN_FOLDER"),
            (tmp_path / "gone.json", {}, "QUESTIONS_FILE_INVALID"), (good, {"model": "MODEL_GONE"}, "LOCAL_MODEL_NOT_USABLE"),
            (good, {"minimum": 0.0}, "MIN_SUCCESS"), (good, {"url": URL.replace("127.0.0.1", "db.corp")}, "LOCAL_DATABASE"),
            (good, {"url": URL.replace("pados_bench_x", "pados")}, "LOCAL_DATABASE"), (good, {"url": "x"}, "URL_INVALID")):
        with pytest.raises(base.NotConfigured, match=code):
            _corpus(folder, questions, monkeypatch, **changes)
    for path, code in ((tmp_path / "gone", "FOLDER_NOT_FOUND"), (folder / "none", "NO_ACCEPTED_DOCUMENT")):
        if path.parent == folder:
            path.mkdir()
        with pytest.raises(base.NotConfigured, match=code):
            _corpus(path, good, monkeypatch)


# --- the result and the exit code ---------------------------------------------------------------------------------
def test_only_complete_success_without_a_stand_in_is_live() -> None:
    good, bad = base.Check("a", "PASS"), base.Check("b", "FAIL", "X")
    assert base.result_of(base.Finding((good,))) == "LIVE_PASS"
    assert base.result_of(base.Finding((good,), ("STAND_IN_X",))) == "SIMULATED_PASS"
    assert {base.result_of(base.Finding(checks)) for checks in ((), (good, bad), (base.Check("c", "SKIPPED"),))} == {"FAIL"}
    assert [name for name, code in base.EXIT_CODES.items() if code == 0] == ["LIVE_PASS"]


def test_the_command_line_writes_evidence_and_exits_with_the_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(main, "get_settings", lambda: Settings(PADOS_KNOWLEDGE_MALWARE_SCANNER="", PADOS_REMOTE_CONFIG=""))
    out = ["--base-url", "http://127.0.0.1:9", "--out", str(tmp_path / "out")]
    assert main.main([*out, "clamav"]) == 3
    (written,) = (tmp_path / "out").iterdir()
    document = json.loads(written.read_text(encoding="utf-8"))
    assert document["result"] == "NOT_CONFIGURED" and document["missing"] and "NOT_CONFIGURED" in capsys.readouterr().out
    assert main.main([*out, "--token-file", str(tmp_path / "none"), "gateway", "--provider", "x"]) == 3
    token = tmp_path / "token"
    token.write_text("value", encoding="utf-8")
    assert main.main([*out, "--token-file", str(token), "gateway", "--provider", "x"]) == 1  # nothing listens there
    assert main.main(["--base-url", "https://pados.corp", "clamav"]) == 1
