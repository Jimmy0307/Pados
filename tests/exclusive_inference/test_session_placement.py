# SPDX-License-Identifier: AGPL-3.0-only
"""A session that was planned for the card and runs on the processor says so, or does not start."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from pados.exclusive_inference import cli, inventory, model_files, placement, session, view
from pados.exclusive_inference.config import ExclusiveConfig, ExclusiveError
from pados.exclusive_inference.control import StateStore
from pados.exclusive_inference.placement import Devices
from tests.exclusive_inference.test_exclusive_inference import FAKE_SERVER, INTERPRETER, config
from tests.exclusive_inference.test_placement import FULL, HOST

__all__ = ["config"]
MIB = 2**20


@pytest.fixture(autouse=True)
def card(monkeypatch: pytest.MonkeyPatch) -> None:
    now = inventory.Resources(32_000, 9_000, 8_192, 344, 0)
    monkeypatch.setattr(inventory, "resources", lambda: now)


def _model_of(config: ExclusiveConfig, mib: int, monkeypatch: pytest.MonkeyPatch) -> None:
    real = model_files.estimate

    def estimate(chosen: ExclusiveConfig, parts: tuple[Path, ...], now: Any, *, on_card: bool = True) -> Any:
        free = 7_000 if on_card and chosen.runtime.gpu_layers != 0 else 0
        found = real(chosen, parts, now, on_card=on_card)
        needed = mib - min(mib, free)
        return model_files.MemoryEstimate(found.parts, mib, min(mib, free), needed, now.ram_available_mib,
                                          needed <= now.ram_available_mib)

    monkeypatch.setattr(model_files, "estimate", estimate)


def _session(config: ExclusiveConfig, tmp_path: Path, log: str, devices: Devices,
             monkeypatch: pytest.MonkeyPatch) -> tuple[session.ExclusiveSession, StateStore, list[int]]:
    store, started = StateStore(tmp_path / "state"), []
    script = tmp_path / "server.py"
    script.write_text(f"print({log!r}, flush=True)\n" + FAKE_SERVER, encoding="utf-8")
    monkeypatch.setattr(placement, "ask_devices", lambda *_: devices)
    monkeypatch.setattr(session, "_LOG_LAG_SECONDS", 1.0)

    def spawn(_argv: list[str], **options: Any) -> subprocess.Popen[bytes]:
        child = subprocess.Popen([INTERPRETER, str(script), str(config.runtime.port), config.runtime.model, "2048", "ok"], **options)
        started.append(child.pid)
        return child

    return session.ExclusiveSession(config, store, approved_plan_id=session.plan(config, store).plan_id, spawn=spawn,
                                    claim=lambda begin: begin()), store, started


def test_a_small_model_on_the_processor_runs_and_is_said_everywhere(
        config: ExclusiveConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _model_of(config, 469, monkeypatch)
    opened, store, _ = _session(config, tmp_path, HOST, Devices(()), monkeypatch)
    monkeypatch.setattr(view, "session_store", lambda: store)
    with opened as running:
        assert running.placement.place == placement.PROCESSOR_ONLY and running.placement.reason == placement.NO_DEVICE
        shown = view.status_view()["session"]
        assert shown["placement"]["place"] == placement.PROCESSOR_ONLY and shown["placement"]["host_mib"] == 857
        assert opened.receipt["memory_estimate"]["gpu_share_mib"] == 0  # and not the promise of 469 MiB
    assert view.status_view()["last_receipt"]["placement"]["place"] == placement.PROCESSOR_ONLY


@pytest.mark.parametrize("paging", [False, True])
def test_a_large_model_is_not_started_without_the_card_it_needs(
        config: ExclusiveConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, paging: bool) -> None:
    config = config.model_copy(update={"accept_paging": paging})
    _model_of(config, 15_000, monkeypatch)  # 8000 MiB outside a working card; 9000 MiB are free
    opened, store, started = _session(config, tmp_path, HOST, Devices(()), monkeypatch)
    with pytest.raises(ExclusiveError, match=session.NEEDS_THE_CARD):
        opened.__enter__()
    assert not started and store.load() is None and opened.receipt["restored"] is True


def test_a_large_model_that_lands_on_the_processor_is_ended_again(
        config: ExclusiveConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The server listed a device and then did not use it."""
    _model_of(config, 15_000, monkeypatch)
    opened, store, started = _session(config, tmp_path, HOST, Devices(("CUDA0: card",)), monkeypatch)
    with pytest.raises(ExclusiveError, match=session.NEEDS_THE_CARD):
        opened.__enter__()
    assert len(started) == 1 and not session.psutil.pid_exists(started[0])
    assert store.load() is None and opened.receipt["placement"]["reason"] == placement.NOT_USED


def test_a_model_on_the_card_is_measured_as_its_own(config: ExclusiveConfig, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    _model_of(config, 1_300, monkeypatch)
    opened, store, started = _session(config, tmp_path, FULL, Devices(("CUDA0: card",)), monkeypatch)
    monkeypatch.setattr(inventory, "resources",
                        lambda: inventory.Resources(32_000, 9_000, 8_192, 2_600 if started else 344, 0))
    with opened as running:
        assert running.placement.place == placement.ON_CARD and running.placement.card_growth_mib == 2_600 - 344
        recorded = store.load()
        assert recorded is not None and recorded.served is not None and recorded.served.placement == running.placement
        found = placement.own_memory(recorded.served.placement, 8192)
        assert (found.card_mib, found.reported_card_mib, found.refusal) == (2_256, 2_130, None)


def test_the_server_finds_the_cache_of_the_driver_and_gets_no_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", "somewhere")
    monkeypatch.setenv("PADOS_CONTROL_TOKEN", "synthetic")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    given = session.server_environment()
    assert given["APPDATA"] == "somewhere" and not {"PADOS_CONTROL_TOKEN", "OPENAI_API_KEY"} & set(given)


def test_a_plan_does_not_start_the_program_that_somebody_configured(
        config: ExclusiveConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A plan is there to look at a configuration before anything of it runs."""
    asked: list[Path] = []
    monkeypatch.setattr(placement, "ask_devices", lambda program, _: asked.append(program) or Devices(("CUDA0: card",)))
    monkeypatch.setattr(cli, "_store", lambda: StateStore(tmp_path / "state"))
    monkeypatch.setattr(cli, "_config", lambda _: config)
    monkeypatch.setattr(cli, "session_obstacle", lambda _: None)
    shown = CliRunner().invoke(cli.exclusive_app, ["plan"])
    assert shown.exit_code == 0 and not asked and json.loads(shown.stdout)["devices"]["names"] is None
    assert "--ask-server" in shown.stderr
    shown = CliRunner().invoke(cli.exclusive_app, ["plan", "--ask-server"])
    assert len(asked) == 1 and json.loads(shown.stdout)["devices"]["names"] == ["CUDA0: card"]


def test_the_page_never_starts_the_program(config: ExclusiveConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_: Any, **__: Any) -> Any:
        raise AssertionError("a page must not run a program")

    monkeypatch.setattr(placement, "ask_devices", never)
    planned = session.plan(config, StateStore(tmp_path / "state"), ())
    assert planned.as_dict()["devices"] == {"names": None, "part": None}
