# SPDX-License-Identifier: AGPL-3.0-only
"""Measure one discovered local model: the supported path behind ``pados model measure``.

It runs the same benchmark, evidence checks and profile derivation as the original Stage B run, for any model that a
configured loopback runtime lists. The identity is what the running runtime reports at that moment, checked against the
model store where one exists. Nothing is downloaded, and the result authorizes nothing: it is a report that
``pados model register`` records and that a person may then authorize.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pados.capability.model import Distribution, LicenseInfo
from pados.compute_node.artifact_identity import LocalArtifactIdentity
from pados.compute_node.backends import LLAMA_CPP_NATIVE, LlamaCppServerBackend
from pados.compute_node.receipts import canonical_hash
from pados.enterprise.secrets import SecretValue
from pados.local_intelligence.bench_summary import load, summarize
from pados.local_intelligence.bench_tasks import BENCHMARK_VERSION
from pados.local_intelligence.benchmark import (
    BenchmarkRefused,
    BenchmarkRunner,
    OllamaClient,
    PinnedArtifact,
    ResourceSampler,
    gpu_compute_apps,
    identity_refusal,
    normalize_digest,
)
from pados.local_intelligence.capture import capture
from pados.local_intelligence.declared_identity import DECLARED_FAMILIES, declare_identity, declared_layer
from pados.local_intelligence.measure_client import BENCHMARK_CONTEXT, FixedWindowClient
from pados.local_intelligence.memory_phase import ModelMemory, of_a_process
from pados.local_intelligence.profile_builder import PinnedIdentity, build_capability_profile, load_evidence, sha256_file
from pados.local_intelligence.runtimes import RuntimeDescriptor, RuntimeEndpoint, RuntimeHealth, describe_runtime
from pados.resources.capability_profile import ModelCapabilityProfile
from pados.resources.models import profile_from_capability

REPORT_FILE = "MODEL_CAPABILITY_PROFILE.json"
PHASES = ("latency", "quality", "context", "memory", "determinism", "concurrency", "timeout", "reload")
REPORT_SCHEMA = "pados.local-intelligence.measurement-report.v1"
UNKNOWN_LICENSE = "LicenseRef-Unknown"
_NAME = re.compile(r"[^A-Za-z0-9_.-]+")
_ENGINE_VERSION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,39}$")


@dataclass(frozen=True)
class MeasurementTarget:
    endpoint: RuntimeEndpoint
    model: str
    declared_context: int | None = None
    credential: SecretValue | None = None
    models_dir: Path | None = None  # the Ollama model store, when it is not the default one


@dataclass(frozen=True)
class Identity:
    digest: str
    version: str
    layers: tuple[tuple[str, int], ...]
    manifest: bytes | None = None  # Ollama's own manifest file


def ollama_models_dir(configured: Path | None) -> Path:
    named = os.environ.get("OLLAMA_MODELS")
    return configured or (Path(named) if named else Path.home() / ".ollama" / "models")


def ollama_manifest_path(models_dir: Path, model: str) -> Path:
    """``qwen3:8b``, ``user/name:tag`` or ``host/user/name:tag`` below ``manifests``."""
    return models_dir.joinpath("manifests", *_manifest_parts(model, "registry.ollama.ai"))


def _manifest_parts(model: str, host: str) -> list[str]:
    name, _, tag = model.rpartition(":") if ":" in model.rsplit("/", 1)[-1] else (model, "", "latest")
    parts = name.split("/")
    if ".." in parts or not all(parts):
        raise BenchmarkRefused("MODEL_NAME_INVALID")
    return [*{1: [host, "library"], 2: [host]}.get(len(parts), []), *parts, tag]


def _manifest_places(models_dir: Path, model: str) -> tuple[Path, Path]:
    return (ollama_manifest_path(models_dir, model),
            models_dir.joinpath("manifests-v2", *_manifest_parts(model, "ollama.com")))


def holds_manifest(models_dir: Path, model: str, digest: str) -> bool:
    """Whether the folder has the manifest of exactly the model that the runtime reports."""
    return any(path.is_file() and f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}" == digest
               for path in _manifest_places(models_dir, model))


def reported_digest(target: MeasurementTarget) -> str | None:
    """The digest under which the runtime serves the model now."""
    return next((normalize_digest(item.digest) for item in _describe(target).models if item.name == target.model), None)


def _stored_manifest(models_dir: Path, model: str, digest: str) -> bytes:
    """The publisher's manifest. Newer Ollama versions rewrite the one below ``manifests`` and keep the original, whose
    digest they report, below ``manifests-v2``. Only a file with the reported digest is taken."""
    found = [path.read_bytes() for path in _manifest_places(models_dir, model) if path.is_file()]
    if not found:
        raise BenchmarkRefused("MODEL_STORE_NOT_FOUND")
    return next((item for item in found if f"sha256:{hashlib.sha256(item).hexdigest()}" == digest), found[0])


def _describe(target: MeasurementTarget) -> RuntimeDescriptor:
    found = declare_identity(describe_runtime(target.endpoint, now=datetime.now(UTC)), target.declared_context)
    if found.health is not RuntimeHealth.HEALTHY:
        raise BenchmarkRefused(found.failure_code or f"RUNTIME_{found.health.value}")
    return found


def _ollama_identity(target: MeasurementTarget, digest: str, version: str) -> Identity:
    manifest = _stored_manifest(ollama_models_dir(target.models_dir), target.model, digest)
    refusal = identity_refusal(PinnedArtifact(target.model, digest), digest, manifest)
    if refusal is not None or f"sha256:{hashlib.sha256(manifest).hexdigest()}" != digest:
        raise BenchmarkRefused(refusal or "LOCAL_MANIFEST_DIGEST_MISMATCH")
    listed = {str(item["digest"]): int(item["size"]) for item in json.loads(manifest)["layers"]}
    return Identity(digest, version, tuple(listed.items()), manifest)


def identify(target: MeasurementTarget) -> Identity:
    """What the runtime serves under this name now, with every file it consists of."""
    found = _describe(target)
    model = next((item for item in found.models if item.name == target.model), None)
    if model is None:
        raise BenchmarkRefused("MODEL_NOT_FOUND")
    digest, version = normalize_digest(model.digest), found.version
    if digest is None:
        raise BenchmarkRefused("MODEL_CONTEXT_WINDOW_NOT_DECLARED" if found.runtime_type in DECLARED_FAMILIES
                               else "MODEL_DIGEST_NOT_REPORTED")
    if version is None:
        raise BenchmarkRefused("RUNTIME_VERSION_NOT_REPORTED")
    if found.runtime_type == "ollama":
        return _ollama_identity(target, digest, version)
    window = target.declared_context if found.runtime_type in DECLARED_FAMILIES else found.limits.get("context_window")
    if window != BENCHMARK_CONTEXT:
        raise BenchmarkRefused(f"RUNTIME_WINDOW_MUST_BE_{BENCHMARK_CONTEXT}")
    if found.runtime_type in DECLARED_FAMILIES:
        return Identity(digest, version, ((declared_layer(found.runtime_type, found.endpoint, target.model, window), 0),))
    return Identity(digest, version, _native_layers(target, digest))


def _native_layers(target: MeasurementTarget, digest: str) -> tuple[tuple[str, int], ...]:
    path = LlamaCppServerBackend("pados-measure", target.endpoint.endpoint).state().model_path
    root = target.endpoint.artifact_root
    artifact = LocalArtifactIdentity(root, target.endpoint.projector).identify(path) if root and path else None
    if artifact is None or artifact.manifest_digest != digest:
        raise BenchmarkRefused("MODEL_ARTIFACT_UNVERIFIABLE")
    return artifact.layers


def _client(target: MeasurementTarget, identity: Identity) -> OllamaClient:
    if target.endpoint.runtime_type == "ollama":
        return OllamaClient(target.endpoint.endpoint)
    return FixedWindowClient(target.endpoint, digest=identity.digest, version=identity.version,
                             credential=target.credential)


def _held_memory(target: MeasurementTarget) -> ModelMemory | None:
    """For a server that keeps its model: what the exclusive session that started it saw, or the driver's figure for the
    program. None for Ollama, where loading and unloading shows it."""
    if target.endpoint.runtime_type == "ollama":
        return None
    from pados.exclusive_inference.live import running_model
    from pados.exclusive_inference.placement import own_memory
    from pados.providers.selection import record_endpoint

    served = running_model()
    if served is not None and record_endpoint(served.endpoint) == record_endpoint(target.endpoint.endpoint):
        return own_memory(served.placement, BENCHMARK_CONTEXT)
    return of_a_process(BENCHMARK_CONTEXT, urlsplit(target.endpoint.endpoint).port or 0, gpu_compute_apps)


def _blobs(target: MeasurementTarget, identity: Identity) -> dict[str, dict[str, int | None]]:
    """The size of each layer's file now. A native file was read in full to identify it, so its size is that one."""
    if target.endpoint.runtime_type != "ollama":
        native = target.endpoint.runtime_type == LLAMA_CPP_NATIVE
        return {digest: {"complete_bytes": size if native else None, "partial_files": 0} for digest, size in identity.layers}
    blobs = ollama_models_dir(target.models_dir) / "blobs"
    state: dict[str, dict[str, int | None]] = {}
    for digest, _ in identity.layers:
        name = digest.replace(":", "-")
        complete = blobs / name
        state[digest] = {"complete_bytes": complete.stat().st_size if complete.is_file() else None,
                         "partial_files": sum(1 for _ in blobs.glob(f"{name}-partial*"))}
    return state


def _write(path: Path, document: object) -> None:
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def _capture(target: MeasurementTarget, out: Path, phase: str) -> None:
    summary = capture(out / f"capture_{phase}", ollama_url="", targets=(target.endpoint,),
                      context_window=target.declared_context, disk_path=str(out))
    _write(out / "logs" / f"capture_{phase}.log", summary)


def _seal(out: Path) -> str:
    """Write ``SHA256SUMS`` over every file; its own digest names the evidence directory."""
    files = sorted(path for path in out.rglob("*") if path.is_file())
    (out / "SHA256SUMS").write_text("".join(f"{sha256_file(p)}  {p.relative_to(out).as_posix()}\n" for p in files),
                                    encoding="utf-8", newline="\n")
    return sha256_file(out / "SHA256SUMS")


def code_identity() -> tuple[str, str]:
    """The installed PADOS version and the digest of the measuring code: an installation has no Git commit."""
    here = Path(__file__).resolve().parent
    names = ("benchmark.py", "bench_summary.py", "memory_basis.py", "memory_phase.py", "measure_client.py", "measurement.py", "profile_builder.py")
    return f"pados-{package_version('pados')}", canonical_hash({name: sha256_file(here / name) for name in names})


def _benchmark(target: MeasurementTarget, identity: Identity, out: Path, log: Callable[[str], None],
               checkpoint: Callable[[], None], memory: ModelMemory | None) -> None:
    raw = out / "BENCHMARK_RAW.jsonl"

    def record(entry: dict[str, object]) -> None:
        with raw.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": time.time(), **entry}, ensure_ascii=False, default=str) + "\n")
        checkpoint()

    manifest = identity.digest.removeprefix("sha256:")
    record({"record_type": "pull", "model": target.model, "skipped": "ALREADY_PRESENT", "identity_refusal": None,
            "observed_manifest_digest": identity.digest, "local_manifest_sha256": manifest,
            "pinned_layers": [digest for digest, _ in identity.layers]})
    names = ("ollama",) if target.endpoint.runtime_type == "ollama" else ("llama-server",)
    BenchmarkRunner(client=_client(target, identity), model=target.model, record=record, log=log, needs_memory=True,
                    own_memory=None if memory is None else lambda _: memory,
                    sampler_factory=lambda: ResourceSampler(process_names=names)).run_all()
    _write(out / "BENCHMARK_SUMMARY.json", summarize(load(raw)))


def _result(target: MeasurementTarget, identity: Identity, blobs: dict[str, Any], out: Path) -> dict[str, Any]:
    commit, tree = code_identity()
    return {"schema": "pados.local-intelligence.measurement-result.v1", "execution": "EXECUTED_BY_PADOS_MODEL_MEASURE",
            "identity": {"commit": commit, "expected_commit": commit, "tree": tree, "expected_tree": tree,
                         "tracked_changes": False, "parity": "PASS"},
            "approved_model": target.model, "approved_manifest_digest": identity.digest,
            "approved_layers": [digest for digest, _ in identity.layers],
            "environment": {"platform": platform.platform(), "python": platform.python_version()},
            "blobs_before": blobs, "blobs_after": _blobs(target, identity), "status": "COMPLETED"}


def _license(spdx: str, version: str) -> LicenseInfo:
    engine = version if _ENGINE_VERSION.fullmatch(version) else "n/a"
    return LicenseInfo(spdx=spdx, engine_version=engine, distribution=Distribution.RUNTIME_OPTIONAL)


def measure(target: MeasurementTarget, out: Path, *, spdx: str = UNKNOWN_LICENSE,
            log: Callable[[str], None] = lambda _: None, checkpoint: Callable[[], None] = lambda: None) -> tuple[ModelCapabilityProfile, Path]:
    """Run the benchmark and write evidence and report into ``out``, a new directory. Raises ``BenchmarkRefused`` or
    ``EvidenceRefused``; a refused run leaves its evidence and no report. ``checkpoint`` is called after each recorded
    answer; an exception of its own kind raised there ends the run."""
    identity = identify(target)
    license_info = _license(spdx, identity.version)  # a wrong SPDX name must not cost a whole run
    memory = _held_memory(target)
    if memory is not None and memory.refusal is not None:  # known now, not after minutes of work
        raise BenchmarkRefused(memory.refusal)
    out.mkdir(parents=True, exist_ok=False)
    (out / "logs").mkdir()
    blobs = _blobs(target, identity)
    _capture(target, out, "before")
    _benchmark(target, identity, out, log, checkpoint, memory)
    _capture(target, out, "after")
    if identify(target) != identity:
        raise BenchmarkRefused("RUNTIME_CHANGED_DURING_MEASUREMENT")
    result = _result(target, identity, blobs, out)
    _write(out / "WINDOWS_M2_RESULT.json", result)
    sealed = _seal(out)
    commit, tree = code_identity()
    pin = PinnedIdentity(target.model, identity.digest, tuple(digest for digest, _ in identity.layers), commit, tree,
                         identity.version, layer_sizes={} if target.endpoint.runtime_type in DECLARED_FAMILIES
                         else dict(identity.layers))
    profile = build_capability_profile(load_evidence(out), pin, archive_sha256=sealed,
                                       weights_visible=target.endpoint.runtime_type not in DECLARED_FAMILIES)
    try:
        description = profile_from_capability(profile, license=license_info)
    except ValueError:  # no sample showed memory of this model on the GPU, so nothing can say whether it fits
        raise BenchmarkRefused("GPU_MEMORY_NOT_MEASURED") from None
    report = out / REPORT_FILE
    _write(report, {"schema": REPORT_SCHEMA, "built_at": datetime.now(UTC).isoformat(), "benchmark": BENCHMARK_VERSION,
                    "profile_id": profile.profile_id, "authorization": "NOT_AUTHORIZED",
                    "catalog_description": description.model_dump(mode="json"),
                    "profile": profile.model_dump(mode="json")})
    return profile, report


def directory_name(provider_id: str, model: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{provider_id}--{_NAME.sub('_', model)[:80]}--{stamp}"
