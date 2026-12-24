"""The contract a cross-device runtime such as exo must meet to stand behind a device (NOT_LIVE_VALIDATED).

PADOS knows no such runtime. It is an OpenAI-compatible address on the device itself: ``pados node init --openai-url``.
These answers are written by hand from the public API shape; no exo cluster was run.
"""
import re
from pathlib import Path
from typing import Any

import pytest

from pados.cli.node import _servers
from pados.compute_node.backends import BackendError, OpenAICompatibleBackend
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.node_setup import DeviceError
from pados.config import Settings

URL = "http://127.0.0.1:52415"
MODELS = {"object": "list", "data": [{"id": "llama-3.2-3b", "object": "model", "owned_by": "exo", "ready": True}]}


class Cluster:
    """Answers one request at a time; the parts of the cluster behind it are not visible to a caller."""

    def __init__(self, status: int = 200, answer: Any = None) -> None:
        self.status, self.answer, self.sent = status, answer, []

    def __call__(self, method: str, url: str, body: Any, timeout: float) -> tuple[int, Any]:
        self.sent.append((method, url, body))
        assert url.startswith(URL + "/v1/")
        return (200, MODELS) if method == "GET" else (self.status, self.answer)


def _run(cluster: Cluster) -> Any:
    return OpenAICompatibleBackend("openai-local", URL, transport=cluster).run(
        NodeCapability.LOCAL_INFERENCE, "llama-3.2-3b", {"messages": [{"role": "user", "content": "Hi"}]},
        max_output_tokens=16, timeout_seconds=5)


def test_models_are_found_and_unknown_fields_are_ignored() -> None:
    found = OpenAICompatibleBackend("openai-local", URL, transport=Cluster()).discover()
    assert [item.backend_model for item in found] == ["llama-3.2-3b"]
    assert found[0].digest is None  # the name is all it states, so the model is never shown as measured or pinned


def test_an_answer_without_usage_is_complete_and_claims_no_counts() -> None:
    cluster = Cluster(answer={"choices": [{"message": {"role": "assistant", "content": "Hello."}}]})
    output = _run(cluster)
    assert output.content == "Hello." and output.runtime["usage"] == {}
    assert cluster.sent[0][2]["stream"] is False


@pytest.mark.parametrize(("status", "answer", "code"), [
    (503, {"error": "a member of the cluster left"}, "BACKEND_HTTP_503"),
    (404, {"error": "model not found"}, "MODEL_NOT_FOUND"),
    (200, {"choices": []}, "BACKEND_SCHEMA_INVALID"),
    (200, {"choices": [{"message": {"content": ""}}]}, "EMPTY_COMPLETION")])
def test_a_cluster_that_falls_apart_is_a_failure_with_a_closed_code(status: int, answer: Any, code: str) -> None:
    with pytest.raises(BackendError, match=code) as raised:
        _run(Cluster(status, answer))
    assert "cluster left" not in str(raised.value)


def test_the_address_must_be_on_the_device_itself() -> None:
    settings = Settings(_env_file=None)
    assert [server.kind for server in _servers(settings, URL, False)] == ["ollama", "openai_compatible"]
    with pytest.raises(DeviceError, match="MODEL_SERVER_MUST_RUN_ON_THIS_COMPUTER"):
        _servers(settings, "http://192.168.1.9:52415", False)


def test_core_names_no_such_runtime() -> None:
    source = Path(__file__).resolve().parents[2] / "src" / "pados"
    word = re.compile(r"\bexo\b", re.IGNORECASE)
    assert not [path for path in source.rglob("*.py") if word.search(path.read_text(encoding="utf-8"))]
