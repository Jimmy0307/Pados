# SPDX-License-Identifier: AGPL-3.0-only
"""``pados model measure`` end to end against stand-ins: a report that registers, and refusals that leave no report."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fake_ollama import FakeOllama
from typer.testing import CliRunner

from pados.capability.model import Distribution, LicenseInfo
from pados.cli import model, model_measure
from pados.config import Settings
from pados.local_intelligence import measurement, memory_phase
from pados.local_intelligence.benchmark import BenchmarkRefused, ResourceSampler
from pados.local_intelligence.memory_basis import ON_PROCESSOR, OWN, memory_basis
from pados.local_intelligence.measurement import (
    REPORT_FILE,
    MeasurementTarget,
    identify,
    ollama_manifest_path,
)
from pados.local_intelligence.runtimes import RuntimeEndpoint
from pados.model_measurements import ollama_store
from pados.resources.capability_profile import ModelCapabilityProfile
from pados.resources.hardware import AcceleratorRuntime
from pados.resources.models import profile_from_capability
from pados.runtime_plane.models import measurements_dir, reports
from tests.runtime_plane.fake_runtime import FakeRuntime

CLI = CliRunner()


class QuietSampler(ResourceSampler):
    """No GPU query: the numbers are not under test and one query costs a process start."""

    used = 7000  # with the model; 0: there is no reading of the card
    others = 600  # what other programs hold all the time
    runtime: FakeOllama | None = None

    def __init__(self, **_: Any) -> None:
        super().__init__(interval=0.05)

    def sample(self) -> dict[str, Any]:
        held = self.used if self.runtime is None or self.runtime.loaded else self.others
        gpu = {"gpu_mem_used_mib": held, "gpu_util_pct": 90} if self.used else {"gpu_unavailable": True}
        return {"t": 0.0, **gpu, "cpu_pct": 1.0, "runtime_rss_mib": 0, "sys_available_mib": 4000}



def store_with(folder: Path, name: str) -> str:
    """An Ollama model store with one model of one small layer; returns the manifest digest."""
    layer = b"weights"
    digest = hashlib.sha256(layer).hexdigest()
    manifest = json.dumps({"layers": [{"digest": f"sha256:{digest}", "size": len(layer)}]}).encode()
    path = ollama_manifest_path(folder, name)
    path.parent.mkdir(parents=True)
    path.write_bytes(manifest)
    (folder / "blobs").mkdir()
    (folder / "blobs" / f"sha256-{digest}").write_bytes(layer)
    return hashlib.sha256(manifest).hexdigest()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Settings, FakeOllama, Path]]:
    models = tmp_path / "models"
    digest = store_with(models, "qwen3:8b")
    monkeypatch.setenv("PADOS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "home" / "pados.env"))
    monkeypatch.setattr(measurement, "ResourceSampler", QuietSampler)
    with FakeOllama(present=True, digest_hex=digest) as runtime:
        monkeypatch.setattr(QuietSampler, "runtime", runtime)
        settings = Settings(_env_file=None, PADOS_MODEL_CATALOG=str(tmp_path / "local" / "catalog.json"),
                            PADOS_COMPUTE_NODES_CONFIG=str(tmp_path / "local" / "nodes.json"),
                            PADOS_PROVIDERS_SETUP=str(tmp_path / "local" / "providers.json"), OLLAMA_BASE_URL=runtime.url)
        monkeypatch.setattr(model, "get_settings", lambda: settings)
        monkeypatch.setattr(model_measure, "get_settings", lambda: settings)
        yield settings, runtime, models


def measure(models: Path, *arguments: str) -> Any:
    return CLI.invoke(model.model_app, ["measure", "ollama-local", "qwen3:8b", "--models-dir", str(models), *arguments])


def test_a_measured_model_registers_and_still_authorizes_nothing(world: Any) -> None:
    settings, _, models = world
    done = measure(models, "--license", "Apache-2.0")
    assert done.exit_code == 0, done.output
    (report,) = reports(settings)
    assert report["kind"] == "ollama" and report["profile_id"] in done.stdout and "NOT_AUTHORIZED" in done.stdout
    registered = CLI.invoke(model.model_app, ["register", report["path"], "--profile-id", report["profile_id"]])
    assert registered.exit_code == 0, registered.output
    listed = CLI.invoke(model.model_app, ["list"])
    assert "qwen3:8b" in listed.stdout and not Path(settings.compute_nodes_config).exists()


def test_without_a_gpu_reading_nothing_claims_that_the_model_fits(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, _, models = world
    monkeypatch.setattr(QuietSampler, "used", 0)
    assert "REFUSED GPU_MEMORY_NOT_MEASURED" in measure(models).output
    assert reports(settings) == []


def _profile(settings: Settings) -> ModelCapabilityProfile:
    (report,) = reports(settings)
    document = json.loads(Path(report["path"]).expanduser().read_text(encoding="utf-8"))
    return ModelCapabilityProfile.model_validate(document["profile"])


def test_the_memory_of_other_programs_is_not_booked_on_the_model(world: Any) -> None:
    settings, _, models = world
    assert measure(models).exit_code == 0
    profile = _profile(settings)
    assert profile.footprint.gpu_memory_mib == 7000 - 600 and memory_basis(profile) == OWN
    assert profile.binding.accelerator is AcceleratorRuntime.CUDA


def test_a_card_that_only_others_use_is_refused_with_the_reason(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, _, models = world
    monkeypatch.setattr(QuietSampler, "others", 7000)  # the same with the model and without it
    monkeypatch.setattr(memory_phase, "SETTLE_STEP", 0.01)
    said = measure(models).output
    assert "REFUSED GPU_MEMORY_BASE_MOVED" in said and "Close programs" in said and "請關閉" in said
    assert reports(settings) == []


def _answers(runtime: FakeOllama) -> int:
    return sum(1 for item in runtime.requests if item["body"].get("messages"))


def test_a_model_that_others_use_ends_the_measurement_at_once(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, runtime, models = world
    monkeypatch.setattr(memory_phase, "SETTLE_SECONDS", 0.5)
    runtime.used_by_others = True
    said = measure(models).output
    assert "REFUSED MODEL_USED_DURING_MEASUREMENT" in said and "Do not use" in said and "請勿使用" in said
    assert _answers(runtime) == 0 and reports(settings) == []


def test_a_model_that_can_not_be_loaded_is_said_at_once(world: Any) -> None:
    settings, runtime, models = world
    runtime.load_fails = True
    done = measure(models)
    assert done.exit_code == 1 and "REFUSED MODEL_COULD_NOT_BE_LOADED" in done.output
    assert "smaller model" in done.output and "較小的模型" in done.output
    assert _answers(runtime) == 1 and reports(settings) == []


def test_a_card_that_moves_ends_the_measurement_before_the_long_tasks(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _, runtime, models = world
    monkeypatch.setattr(QuietSampler, "others", 7000)
    monkeypatch.setattr(memory_phase, "SETTLE_STEP", 0.01)
    assert "REFUSED GPU_MEMORY_BASE_MOVED" in measure(models).output
    assert _answers(runtime) <= memory_phase.CYCLES


def test_a_model_on_the_processor_gets_a_profile_that_says_so(world: Any) -> None:
    settings, runtime, models = world
    runtime.size_vram = 0
    assert measure(models).exit_code == 0
    profile = _profile(settings)
    assert profile.binding.accelerator is AcceleratorRuntime.CPU and memory_basis(profile) == ON_PROCESSOR
    assert profile.footprint.gpu_memory_mib == 0 and profile.footprint.resident_size_mib == 6104
    described = profile_from_capability(profile, license=LicenseInfo(spdx="MIT", engine_version="1", distribution=Distribution.RUNTIME_OPTIONAL))
    assert described.runtimes == (AcceleratorRuntime.CPU,) and (described.ram_mb, described.vram_mb) == (6104, 0)


@pytest.mark.parametrize(("change", "code"), [
    ({"provider": "nobody"}, "PROVIDER_NOT_CONFIGURED"), ({"model": "absent:1b"}, "MODEL_NOT_FOUND"),
    ({"models": "elsewhere"}, "MODEL_STORE_NOT_FOUND")])
def test_refusals_name_their_reason_and_leave_no_report(world: Any, tmp_path: Path, change: dict[str, str],
                                                        code: str) -> None:
    settings, _, models = world
    done = CLI.invoke(model.model_app, ["measure", change.get("provider", "ollama-local"), change.get("model", "qwen3:8b"),
                                        "--models-dir", str(tmp_path / change["models"] if "models" in change else models)])
    assert done.exit_code == 1 and f"REFUSED {code}" in done.output
    assert not list(measurements_dir(settings).glob(f"*/{REPORT_FILE}"))


@pytest.mark.parametrize(("moved", "named"), [("store", "store/models"), ("store/models", "store")])
def test_the_folder_that_the_running_ollama_uses_is_found_beside_the_one_that_is_named(
        world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved: str, named: str) -> None:
    settings, _, models = world
    (tmp_path / moved).parent.mkdir(exist_ok=True)
    models.rename(tmp_path / moved)
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / named))
    monkeypatch.setattr(ollama_store, "running_folders", lambda: iter(()))
    done = CLI.invoke(model.model_app, ["measure", "ollama-local", "qwen3:8b"])
    assert done.exit_code == 0, done.output
    assert len(reports(settings)) == 1


def test_a_folder_beside_the_named_one_with_another_model_of_that_name_is_never_taken(
        world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, _, models = world
    (tmp_path / "store").mkdir()
    models.rename(tmp_path / "store" / "models")
    path = ollama_manifest_path(tmp_path / "store" / "models", "qwen3:8b")
    path.write_bytes(path.read_bytes() + b" ")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "store"))
    monkeypatch.setattr(ollama_store, "running_folders", lambda: iter(()))
    monkeypatch.setattr(ollama_store, "configured_folders", lambda: iter([tmp_path / "store"]))
    done = CLI.invoke(model.model_app, ["measure", "ollama-local", "qwen3:8b"])
    assert "REFUSED MODEL_STORE_NOT_FOUND" in done.output and not reports(settings)


def test_a_manifest_that_is_not_the_served_one_is_refused(world: Any) -> None:
    _, _, models = world
    path = ollama_manifest_path(models, "qwen3:8b")
    path.write_bytes(path.read_bytes() + b" ")
    assert "REFUSED" in measure(models).output


def test_the_publishers_manifest_that_newer_ollama_versions_keep_apart_is_found(world: Any) -> None:
    """Ollama 0.40 rewrites the manifest below ``manifests`` and reports the digest of the original."""
    settings, _, models = world
    rewritten = ollama_manifest_path(models, "qwen3:8b")
    original = models / "manifests-v2" / "ollama.com" / "library" / "qwen3" / "8b"
    original.parent.mkdir(parents=True)
    original.write_bytes(rewritten.read_bytes())
    rewritten.write_bytes(rewritten.read_bytes() + b" ")
    assert measure(models).exit_code == 0 and list(measurements_dir(settings).glob(f"*/{REPORT_FILE}"))
    original.write_bytes(original.read_bytes() + b"\n")  # neither is the one the runtime reports
    assert "REFUSED" in measure(models).output


def test_a_server_that_names_no_weights_needs_the_owners_window() -> None:
    with FakeRuntime() as runtime:
        endpoint = RuntimeEndpoint(runtime_id="test-runtime", runtime_type="openai_compatible", endpoint=runtime.url)
        with pytest.raises(BenchmarkRefused, match="MODEL_CONTEXT_WINDOW_NOT_DECLARED"):
            identify(MeasurementTarget(endpoint, "tiny:1b"))
        with pytest.raises(BenchmarkRefused, match="RUNTIME_WINDOW_MUST_BE_8192"):
            identify(MeasurementTarget(endpoint, "tiny:1b", 4096))
        assert identify(MeasurementTarget(endpoint, "tiny:1b", 8192)).digest.startswith("sha256:")


@pytest.mark.parametrize("name", ["../x:1", "a/../b:1", ""])
def test_a_model_name_cannot_leave_the_store(tmp_path: Path, name: str) -> None:
    with pytest.raises(BenchmarkRefused, match="MODEL_NAME_INVALID"):
        ollama_manifest_path(tmp_path, name)


def test_authorizing_a_gateway_needs_a_person_at_the_terminal(world: Any, tmp_path: Path) -> None:
    from pados.providers.setup import ProvidersSetupStore, parse_settings, upsert
    from tests.compute_node.gateway_support import sim_contract

    settings, _, _ = world
    contract = tmp_path / "gateway.json"
    contract.write_text(json.dumps(sim_contract("http://127.0.0.1:9")), encoding="utf-8")
    ProvidersSetupStore(settings.providers_setup_path).update(0, lambda setup: upsert(setup, parse_settings({
        "provider_id": "gw", "kind": "enterprise_gateway", "enabled": True, "contract_path": str(contract),
        "max_classification": "INTERNAL"})))
    done = CLI.invoke(model.model_app, ["authorize-gateway", "gw", "sim-large", "--project",
                                        "00000000-0000-4000-8000-000000000001"], input="yes\n")
    assert done.exit_code == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in done.output
    assert not Path(settings.compute_nodes_config).exists()
