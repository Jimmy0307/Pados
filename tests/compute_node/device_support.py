"""A device as its owner makes it (``pados node init``), served with TLS on a loopback port of this process."""
from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import uvicorn

from pados.cli.node import server_options
from pados.compute_node.config import NodeConfig
from pados.compute_node.node_setup import TEST_SERVER, JoinCode, NodePlan, init_node
from pados.compute_node.service import NodeRuntime, create_node_app
from pados.config import Settings

PROJECT_A = "00000000-0000-4000-8000-00000000000a"
PROJECT_B = "00000000-0000-4000-8000-00000000000b"
NOW = "2026-12-24T00:00:00+00:00"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def home_settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, PADOS_PROVIDERS_SETUP=str(tmp_path / "home" / "providers.json"),
                    PADOS_COMPUTE_NODES_CONFIG="")


@dataclass(frozen=True)
class Device:
    config: NodeConfig
    code: JoinCode
    runtime: NodeRuntime


def set_up(directory: Path, port: int | None = None) -> tuple[NodeConfig, JoinCode]:
    plan = NodePlan("Second computer", "127.0.0.1", port or free_port(), False, (TEST_SERVER,))
    return init_node(directory, plan, now=lambda: NOW)


@contextmanager
def serving(config: NodeConfig, code: JoinCode) -> Iterator[Device]:
    runtime = NodeRuntime(config)
    server = uvicorn.Server(uvicorn.Config(create_node_app(runtime), host=config.bind_host, port=config.port,
                                           log_level="error", **server_options(config)))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline and thread.is_alive()
        time.sleep(0.01)
    try:
        yield Device(config, code, runtime)
    finally:
        server.should_exit = True
        thread.join(10)
        runtime.jobs.shutdown()
