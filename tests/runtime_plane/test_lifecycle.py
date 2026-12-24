# SPDX-License-Identifier: AGPL-3.0-only
"""PADOS starts what the owner configured and stops only that. The server is a small script, never a real model."""
from __future__ import annotations

import json
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psutil
import pytest

from pados.cli.runtime import configure_launch
from pados.config import Settings
from pados.exclusive_inference.inventory import Resources
from pados.runtime_plane.process_start import process_start
from pados.providers.setup import ProvidersSetupStore, SetupError, loopback_port, set_enabled
from pados.runtime_plane import lifecycle as lifecycle_module
from pados.runtime_plane.lifecycle import RUNNING, STOPPED, LifecycleError, RuntimeLifecycle, Started

SCRIPT = Path(__file__).with_name("server_script.py")
FREE = Resources(ram_total_mib=32000, ram_available_mib=16000, vram_total_mib=None, vram_used_mib=None,
                 gpu_utilization_percent=None)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class World:
    def __init__(self, folder: Path) -> None:
        self.model = folder / "tiny.gguf"
        self.model.write_bytes(b"GGUF" + b"\0" * 64)
        self.port = free_port()
        self.settings = Settings(_env_file=None, PADOS_PROVIDERS_SETUP=str(folder / "local" / "providers.json"))
        self.store = ProvidersSetupStore(self.settings.providers_setup_path)
        self.commands: list[list[str]] = []
        self.environments: list[dict[str, str]] = []
        self.serve: tuple[str, int] = (str(self.model), 8192)
        self.configure()
        self.lifecycle = self.make()

    def configure(self, enabled: bool = True) -> None:
        launch = {"executable": sys.executable, "model": str(self.model), "context_tokens": 8192,
                  "ready_timeout_seconds": 20}
        self.store.update(self.store.load().revision, lambda setup: set_enabled(
            configure_launch(setup, "tiny", self.port, launch), "tiny", enabled))

    def make(self, **change: Any) -> RuntimeLifecycle:
        def spawn(command: list[str], **options: Any) -> subprocess.Popen[bytes]:
            self.commands.append(command)
            self.environments.append(options["env"])
            return subprocess.Popen([sys.executable, str(SCRIPT), str(self.port), self.serve[0], str(self.serve[1])],
                                    **options)

        values: dict[str, Any] = {"spawn": spawn, "resources": lambda: FREE, "exclusive": lambda: False, **change}
        return RuntimeLifecycle(self.settings, **values)

    def pid(self) -> int:
        return int(json.loads(self.lifecycle.path.read_text(encoding="utf-8"))["runtimes"]["tiny"]["pid"])


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    made = World(tmp_path)
    yield made
    if made.lifecycle.path.exists() and "tiny" in made.lifecycle._load():
        made.lifecycle.stop("tiny")


def code(action: Callable[[], object]) -> str:
    with pytest.raises(LifecycleError) as refused:
        action()
    return refused.value.code


def test_start_verify_and_stop_from_another_process_object(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_CONTROL_TOKEN_FOR_TEST", "not-for-the-server")
    world.lifecycle.start("tiny")
    assert world.lifecycle.wait_ready("tiny")["state"] == RUNNING
    command = world.commands[0]
    assert command[command.index("--host") + 1] == "127.0.0.1" and command[command.index("--alias") + 1] == "tiny.gguf"
    assert "PADOS_CONTROL_TOKEN_FOR_TEST" not in world.environments[0]
    assert code(lambda: world.lifecycle.start("tiny")) == "RUNTIME_ALREADY_STARTED"
    pid = world.pid()
    assert world.make().stop("tiny") == {"state": STOPPED, "was_running": True}  # a new process has only the record
    assert not psutil.pid_exists(pid)
    assert code(lambda: world.lifecycle.stop("tiny")) == "RUNTIME_NOT_STARTED_BY_PADOS"


def test_a_server_somebody_else_started_is_neither_replaced_nor_stopped(world: World) -> None:
    other = subprocess.Popen([sys.executable, str(SCRIPT), str(world.port), str(world.model), "8192"])
    try:
        while not world.lifecycle._answers(world.lifecycle.provider("tiny")):
            assert other.poll() is None
        assert code(lambda: world.lifecycle.start("tiny")) == "PORT_IN_USE"
        assert code(lambda: world.lifecycle.stop("tiny")) == "RUNTIME_NOT_STARTED_BY_PADOS"
        assert other.poll() is None
    finally:
        other.kill()
        other.wait(10)


def test_a_second_start_waits_until_the_first_has_taken_its_memory(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.lifecycle.start("tiny")
    records = world.lifecycle._load()
    monkeypatch.setattr(world.lifecycle, "_answers", lambda item: False)
    with pytest.raises(LifecycleError, match="ANOTHER_RUNTIME_IS_STARTING"):
        world.lifecycle._refuse_while_loading(records)


def test_a_reused_process_id_is_never_ended(world: World) -> None:
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        world.lifecycle.path.write_text(json.dumps({"schema": "pados.started-runtimes.v1", "runtimes": {"tiny": {
            "pid": bystander.pid, "created": 1.0, "started_at": "x", "model": "tiny.gguf"}}}), encoding="utf-8")
        assert world.lifecycle.stop("tiny") == {"state": STOPPED, "was_running": False}
        assert bystander.poll() is None
    finally:
        bystander.kill()
        bystander.wait(10)


def test_a_server_with_another_model_is_stopped_again(world: World) -> None:
    world.serve = (str(world.model.with_name("other.gguf")), 8192)
    world.lifecycle.start("tiny")
    pid = world.pid()
    assert code(lambda: world.lifecycle.wait_ready("tiny")) == "RUNTIME_SERVES_ANOTHER_MODEL"
    assert not psutil.pid_exists(pid)


def test_refusals_before_anything_starts(world: World) -> None:
    small = Resources(ram_total_mib=32000, ram_available_mib=100, vram_total_mib=None, vram_used_mib=None,
                      gpu_utilization_percent=None)
    assert code(lambda: world.make(resources=lambda: small).start("tiny")) == "MODEL_DOES_NOT_FIT"
    assert code(lambda: world.make(exclusive=lambda: True).start("tiny")) == "EXCLUSIVE_SESSION_ACTIVE"
    assert code(lambda: world.lifecycle.start("nobody")) == "PROVIDER_NOT_CONFIGURED"
    world.configure(enabled=False)
    assert code(lambda: world.lifecycle.start("tiny")) == "PROVIDER_DISABLED"
    world.model.unlink()
    world.configure()
    assert code(lambda: world.lifecycle.start("tiny")) == "MODEL_NOT_FOUND"
    assert world.commands == []


def test_only_the_native_kind_can_have_a_launch_entry(world: World) -> None:
    from pados.providers.setup import parse_settings, upsert

    setup = upsert(world.store.load(), parse_settings({
        "provider_id": "lan", "kind": "openai_compatible", "endpoint": "http://127.0.0.1:9"}))
    with pytest.raises(SetupError, match="PROVIDER_LAUNCH_ONLY_FOR_LLAMA_CPP_NATIVE"):
        configure_launch(setup, "lan", 1234, {"model": str(world.model), "executable": sys.executable})


def test_a_server_that_cannot_be_recorded_is_ended(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(_records: object) -> None:
        raise OSError("disk full")

    started: list[int] = []
    launch = world.lifecycle._launch

    def remember(*values: Any) -> subprocess.Popen[bytes]:
        process = launch(*values)
        started.append(process.pid)
        return process

    monkeypatch.setattr(world.lifecycle, "_launch", remember)
    monkeypatch.setattr(world.lifecycle, "_save", full)
    assert code(lambda: world.lifecycle.start("tiny")) == "RUNTIME_NOT_RECORDED"
    assert len(started) == 1 and not psutil.pid_exists(started[0])


def test_stopping_also_ends_what_the_server_started_and_nothing_else(world: World) -> None:
    child_code = "import subprocess,sys,time;print(subprocess.Popen([sys.executable,'-c','import time;time.sleep(90)']).pid,flush=True);time.sleep(90)"
    parent = subprocess.Popen([sys.executable, "-c", child_code], stdout=subprocess.PIPE)
    other = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(90)"])
    try:
        assert parent.stdout is not None
        child = psutil.Process(int(parent.stdout.readline()))
        record = Started(parent.pid, process_start(psutil.Process(parent.pid)), "2026-12-23T00:00:00+00:00", "tiny.gguf")
        world.lifecycle.directory.mkdir(parents=True, exist_ok=True)
        world.lifecycle._save({"tiny": record})
        assert world.lifecycle.stop("tiny")["was_running"] is True
        assert not child.is_running() and other.poll() is None
    finally:
        other.kill()
        parent.kill()
        parent.communicate()
        other.wait()


def test_a_program_that_takes_over_the_address_is_not_taken_for_the_started_server(world: World) -> None:
    """The answer, the model and the window are right, but the server PADOS started does not listen there."""
    def spawn_silent(command: list[str], **options: Any) -> subprocess.Popen[bytes]:
        return subprocess.Popen([sys.executable, "-c", "import time;time.sleep(90)"], **options)

    lifecycle = world.make(spawn=spawn_silent)
    lifecycle.start("tiny")
    stranger = subprocess.Popen([sys.executable, str(SCRIPT), str(world.port), str(world.model), "8192"])
    try:
        assert code(lambda: lifecycle.wait_ready("tiny")) == "RUNTIME_PORT_TAKEN_BY_ANOTHER_PROGRAM"
        assert stranger.poll() is None and lifecycle._load() == {}
    finally:
        stranger.kill()
        stranger.wait()


def test_a_child_that_appears_while_the_server_ends_is_ended_too(monkeypatch: pytest.MonkeyPatch) -> None:
    parent = subprocess.Popen([sys.executable, "-c",
                               "import subprocess,sys,time;print(0,flush=True);input();print(subprocess.Popen([sys.executable,'-c',"
                               "'import time;time.sleep(90)'],stdin=subprocess.DEVNULL).pid,flush=True);time.sleep(90)"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert parent.stdout is not None and parent.stdout.readline()  # it runs, also behind a venv launcher
    found, late, real = [], [], lifecycle_module._descendants

    def first_look_is_too_early(family: dict[int, float]) -> list[psutil.Process]:
        found.append(real(family))
        if len(found) == 1:
            assert parent.stdin is not None and parent.stdout is not None
            parent.stdin.write(b"\n")
            parent.stdin.flush()
            late.append(psutil.Process(int(parent.stdout.readline())))
        return found[-1]

    monkeypatch.setattr(lifecycle_module, "_descendants", first_look_is_too_early)
    try:
        lifecycle_module._end_tree(psutil.Process(parent.pid))
        assert not late[0].is_running()
    finally:
        parent.kill()
        parent.communicate()


def test_a_server_is_only_started_at_an_exact_address() -> None:
    """``localhost`` can lead to ``[::1]``, where a program of somebody else may listen on the same port."""
    assert loopback_port("http://127.0.0.1:8080") == 8080
    assert [loopback_port(text) for text in ("http://localhost:8080", "http://[::1]:8080", "http://127.0.0.2:8080", None)] == [None] * 4


def test_a_projector_is_given_to_the_server_and_counts_as_memory(world: World) -> None:
    projector = world.model.with_name("mmproj.gguf")
    projector.write_bytes(b"GGUF" + b"\0" * (3 * 2**20))
    launch = {"executable": sys.executable, "model": str(world.model), "projector": str(projector)}

    def use(entry: dict[str, Any]) -> None:
        world.store.update(world.store.load().revision, lambda setup: set_enabled(
            configure_launch(setup, "tiny", world.port, entry), "tiny", True))

    use(launch)
    tight = Resources(ram_total_mib=32000, ram_available_mib=2050, vram_total_mib=None, vram_used_mib=None,
                      gpu_utilization_percent=None)
    assert code(lambda: world.make(resources=lambda: tight).start("tiny")) == "MODEL_DOES_NOT_FIT"
    use({**launch, "projector": None})
    world.make(resources=lambda: tight).start("tiny")
    world.lifecycle.stop("tiny")
    use(launch)
    world.lifecycle.start("tiny")
    assert "--mmproj" not in world.commands[0]
    assert world.commands[1][world.commands[1].index("--mmproj") + 1] == str(projector)
    world.lifecycle.stop("tiny")
    projector.unlink()
    assert code(lambda: world.lifecycle.start("tiny")) == "PROJECTOR_NOT_FOUND"
    with pytest.raises(SetupError, match="PROVIDER_LAUNCH_PATH_MUST_BE_LOCAL_ABSOLUTE"):
        use({**launch, "projector": "mmproj.gguf"})
