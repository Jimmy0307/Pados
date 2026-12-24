# SPDX-License-Identifier: AGPL-3.0-only
"""The model of a running exclusive session: recorded only once it is ready, gone with the session, and the only model
that PADOS may call meanwhile."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from pados.config import Settings
from pados.exclusive_inference import control, live, session
from pados.exclusive_inference.config import ExclusiveConfig, ExclusiveError
from pados.exclusive_inference.control import Served, StateStore
from pados.providers.diagnostics import ProviderDiagnostics
from pados.providers.setup import ProvidersSetup, SetupError, parse_settings
from pados.runtime_plane.capacity import exclusive_admits, reservation_book
from pados.runtime_plane.reservations import Demand, ReservationRefused
from tests.exclusive_inference.test_exclusive_inference import _open, config

__all__ = ["config"]


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StateStore:
    monkeypatch.setenv("PADOS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "home" / "pados.env"))
    return live.session_store()


def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, PADOS_PROVIDERS_SETUP=str(tmp_path / "providers.json"))


def _demand(served: Served, **change: Any) -> Demand:
    return Demand(**{"provider_id": "exclusive-session", "model": served.model, "purpose": "CHAT", "hold_seconds": 5.0,
                     "endpoint": served.endpoint, **change})


def test_only_the_model_of_the_running_session_may_be_called(config: ExclusiveConfig, store: StateStore,
                                                             tmp_path: Path) -> None:
    book = reservation_book(_settings(tmp_path))
    with _open(config, store, tmp_path) as running:
        served = live.running_model()
        assert served is not None and served.endpoint == running.endpoint and served.context_tokens == 2048
        with book.reserve(_demand(served)) as ticket:
            assert ticket.state == "ACTIVE"
        for other in ({"model": "qwen3:8b"}, {"endpoint": "http://127.0.0.1:11434"}, {"endpoint": None}):
            with pytest.raises(ReservationRefused, match="^EXCLUSIVE_SESSION_ACTIVE$"), \
                    book.reserve(_demand(served, **other)):
                pytest.fail("only the session's model may run")
    assert live.running_model() is None and book.snapshot() == ()
    with book.reserve(_demand(served, model="qwen3:8b")):
        pass  # after the session every model is available again


def test_nothing_is_admitted_before_ready_after_a_crash_or_with_an_unreadable_record(store: StateStore) -> None:
    served = Served("http://127.0.0.1:18080", "m.gguf", str(store.directory / "m.gguf"), 8192)
    state = store.begin()
    assert live.running_model() is None and not exclusive_admits(_demand(served))
    state = store.save(replace(state, server_pid=state.owner_pid, server_created=state.owner_created, served=served))
    assert live.running_model() == served and exclusive_admits(_demand(served))
    store.save(replace(state, server_created=1.0))  # the server ended by itself
    assert live.running_model() is None
    store.save(replace(state, owner_created=1.0))  # the session crashed
    assert live.running_model() is None and not exclusive_admits(_demand(served))
    store.path.write_text("{", encoding="utf-8")
    assert live.running_model() is None and not exclusive_admits(_demand(served))


def test_ending_withdraws_the_model_before_the_server_stops(store: StateStore, monkeypatch: pytest.MonkeyPatch) -> None:
    served = Served("http://127.0.0.1:18080", "m.gguf", "m.gguf", 8192)
    state = store.save(replace(store.begin(), served=served))
    seen: list[object] = []

    def stopping(_state: control.SessionState) -> str:
        recorded = store.load()
        seen.append(recorded.served if recorded else "gone")
        return "STOPPED"

    monkeypatch.setattr(control, "stop_server", stopping)
    control.restore(store, state)
    assert seen == [None]


def test_a_record_of_an_earlier_version_still_loads_and_can_be_restored(store: StateStore) -> None:
    document = {**store.begin().as_dict()}
    document.pop("served")
    document["owner"] = {**document["owner"], "created": 1.0}
    store.path.write_text(json.dumps(document), encoding="utf-8")
    recorded = store.load()
    assert recorded is not None and recorded.served is None
    assert session.recover(store)["status"] == "RESTORED"


def test_a_damaged_served_entry_is_refused(store: StateStore) -> None:
    document = {**store.begin().as_dict(), "served": {"endpoint": 3}}
    store.path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ExclusiveError, match="^EXCLUSIVE_STATE_UNREADABLE$"):
        store.load()


def test_the_session_is_a_provider_only_while_it_runs(config: ExclusiveConfig, store: StateStore, tmp_path: Path) -> None:
    diagnostics = ProviderDiagnostics(_settings(tmp_path))
    with _open(config, store, tmp_path) as running:
        found = {item.provider_id: (item, source) for item, source in diagnostics.providers(ProvidersSetup())}
        item, source = found["exclusive-session"]
        assert source == "exclusive_session" and item.endpoint == running.endpoint and item.enabled
        assert item.kind == "llama_cpp_native" and item.artifact_root == str(Path(config.runtime.model).parent)
        assert item.max_classification.value == "INTERNAL"
    assert "exclusive-session" not in {item.provider_id for item, _ in diagnostics.providers(ProvidersSetup())}


def test_the_projector_of_a_session_is_recorded() -> None:
    served = Served("http://127.0.0.1:1", "m", "/models/m.gguf", 8192, "/models/mmproj.gguf")
    found = control._served(vars(served))
    assert found == served
    old = {key: value for key, value in vars(served).items() if key != "projector"}
    earlier = control._served(old)  # written by an earlier version
    assert earlier is not None and earlier.projector is None


def test_nobody_can_take_the_name_of_the_session_provider() -> None:
    with pytest.raises(SetupError, match="^PROVIDER_ID_RESERVED$"):
        parse_settings({"provider_id": "exclusive-session", "kind": "ollama", "endpoint": "http://127.0.0.1:11434"})
