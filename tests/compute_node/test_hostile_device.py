"""What a broken or hostile device can cost this computer: a bounded amount of memory and time, and nobody else's."""
import json
import time
import tracemalloc
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from device_support import PROJECT_A, Device, home_settings, serving, set_up
from hostile_device import Reply, answering, bomb, drip, endless, whole

from pados.compute_node.bounded_http import MAX_ANSWER_BYTES
from pados.compute_node.device_registry import change_registry, load_registry, registry_path
from pados.compute_node.dispatch import DispatchState, DispatchStore, new_dispatch
from pados.compute_node.enrolment import add_device
from pados.compute_node.monitor import run_round
from pados.compute_node.registry import NodeClient, NodeClientError, NodeRegistration, NodeRegistry
from pados.config import Settings

SECONDS = 1.0
HEAD = b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: 5000\r\n\r\n"


def _client(endpoint: str) -> NodeClient:
    return NodeClient(NodeRegistration(node_id="lcn-" + "a" * 20, endpoint=endpoint, auth_ref="secretref://env/X"), "k" * 40,
                      timeout=SECONDS)


@pytest.mark.parametrize(("reply", "code"), [
    pytest.param(bomb(64), "NODE_ANSWER_ENCODING_REFUSED", id="compressed"),
    pytest.param(whole(b"{}", "content-encoding: br"), "NODE_ANSWER_ENCODING_REFUSED", id="other-encoding"),
    pytest.param(whole(b"{}", f"content-length: {10**9}", length=False), "NODE_ANSWER_TOO_LARGE", id="stated-too-large"),
    pytest.param(endless, "NODE_ANSWER_TOO_LARGE", id="endless"),
    pytest.param(whole(b"[" * 200_000), "NODE_SCHEMA_INVALID", id="nested"),
    pytest.param(drip(HEAD), "NODE_TIMEOUT", id="dripped-body"),
    pytest.param(drip(b"HTTP/1.1 200 OK\r\nx-slow: "), "NODE_TIMEOUT", id="dripped-headers")])
def test_an_answer_is_bounded_in_size_form_and_time(reply: Reply, code: str) -> None:
    with answering(reply) as endpoint:
        client = _client(endpoint)
        tracemalloc.start()
        started = time.monotonic()
        try:
            with pytest.raises(NodeClientError) as caught:
                client.verified("/capabilities")
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
            client.close()
    assert caught.value.code == code
    assert time.monotonic() - started < SECONDS + 3
    assert peak < 20 * MAX_ANSWER_BYTES  # the bomb holds 64 MiB, a list of its pieces more


def test_an_artifact_has_its_own_limit_and_is_not_unpacked() -> None:
    with answering(bomb(64)) as endpoint, pytest.raises(NodeClientError, match="NODE_ANSWER_ENCODING_REFUSED"):
        _client(endpoint).artifact("sha256:" + "0" * 64)


def test_a_device_is_asked_for_a_plain_answer() -> None:
    seen: list[bytes] = []
    with answering(whole(b"{}"), seen) as endpoint, pytest.raises(NodeClientError):
        _client(endpoint).verified("/capabilities")
    assert b"accept-encoding: identity\r\n" in seen[0].lower() and seen[0].lower().count(b"accept-encoding") == 1


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return home_settings(tmp_path)


@pytest.fixture
def device(tmp_path: Path, settings: Settings) -> Iterator[Device]:
    config, code = set_up(tmp_path / "device")
    with serving(config, code) as running:
        add_device(settings, code)
        yield running


def test_a_slow_device_delays_neither_the_look_nor_the_cancellation_of_another(device: Device, settings: Settings) -> None:
    path = registry_path(settings)
    with answering(drip(HEAD)) as endpoint:
        def slow_first(registry: NodeRegistry) -> NodeRegistry:
            good = registry.nodes[0]
            slow = [good.model_copy(update={"node_id": f"lcn-{index:020x}", "endpoint": endpoint, "tls_certificate": None})
                    for index in range(8)]
            return registry.model_copy(update={"nodes": (*slow, good), "probe_timeout_seconds": 2.0})

        change_registry(path, slow_first)
        registry = load_registry(path)
        store = DispatchStore(registry.state_dir)
        item = new_dispatch(work_id="w", request_id="r", node_id=device.code.node_id, node_name="n", model_id="m",
                            project_id=PROJECT_A)
        store.save(replace(item, state=DispatchState.CANCEL_PENDING))
        started = time.monotonic()
        run_round(settings, lambda *_: False)
        took = time.monotonic() - started
    assert took < 8 * 2.0  # one after the other they would need more
    told = store.load("r")
    assert told is not None and told.state is DispatchState.CANCELLED
    # added and not authorized here: it answered and proved who it is
    probe = json.loads((registry.state_dir / "probes" / f"{device.code.node_id}.json").read_text(encoding="utf-8"))
    assert probe["state"] == "UNAUTHORIZED" and probe["probed_at"] > (datetime.now(UTC) - timedelta(seconds=60)).isoformat()
