# SPDX-License-Identifier: AGPL-3.0-only
"""The model's files, and whether this machine has the memory for them. Reading only."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from pados.compute_node.artifact_identity import LocalArtifactIdentity
from pados.compute_node.gguf import GgufError, check_split_part, split_parts
from pados.exclusive_inference.config import ExclusiveConfig, ExclusiveError
from pados.exclusive_inference.inventory import Resources

_MIB = 2**20
# Kept free on the GPU for the context, the compute buffers and the desktop when the model's share is estimated.
GPU_WORKING_MIB = 1024


@dataclass(frozen=True)
class MemoryEstimate:
    """What the model's size implies. ``fits`` is None when the file sizes are not known."""

    parts: int
    model_mib: int
    gpu_share_mib: int
    ram_needed_mib: int
    ram_available_mib: int
    fits: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def model_parts(model: Path) -> tuple[Path, ...]:
    """Every file of the model, each part checked against its own header. Raises ``ExclusiveError``."""
    try:
        parts = split_parts(model)
    except GgufError:
        raise ExclusiveError("MODEL_PARTS_INVALID") from None
    if not parts[0].is_file():
        raise ExclusiveError("MODEL_NOT_FOUND")
    if any(not part.is_file() for part in parts):
        raise ExclusiveError("MODEL_PART_MISSING")
    if len(parts) > 1:
        try:
            for index, part in enumerate(parts):
                with part.open("rb") as handle:
                    check_split_part(handle, index, len(parts))
        except (OSError, GgufError):
            raise ExclusiveError("MODEL_PARTS_INVALID") from None
    return parts


def _projector(config: ExclusiveConfig) -> tuple[Path, ...]:
    if config.runtime.projector is None:
        return ()
    if not (path := Path(config.runtime.projector)).is_file():
        raise ExclusiveError("PROJECTOR_NOT_FOUND")
    return (path,)


def estimate(config: ExclusiveConfig, parts: tuple[Path, ...], now: Resources, *, on_card: bool = True) -> MemoryEstimate:
    """RAM for the part of the model that the GPU cannot hold, plus the configured margin.

    An estimate from file sizes, not a measurement: a GPU whose free memory is unknown counts as none, and
    so does every GPU when the server program can not use one (``on_card``)."""
    size = -(-sum(part.stat().st_size for part in (*parts, *_projector(config))) // _MIB)
    offloads = on_card and config.runtime.gpu_layers != 0
    gpu = min(size, max(0, (now.vram_free_mib or 0) - GPU_WORKING_MIB)) if offloads else 0
    needed = size - gpu + config.ram_margin_mib
    return MemoryEstimate(len(parts), size, gpu, needed, now.ram_available_mib, needed <= now.ram_available_mib)


def verify_identity(config: ExclusiveConfig) -> str | None:
    """The manifest digest over every part, compared with the configured one. Reads all bytes of the model."""
    if config.runtime.expected_manifest_digest is None:
        return None
    digest = manifest_digest(Path(config.runtime.model), config.runtime.projector)
    if digest != config.runtime.expected_manifest_digest:
        raise ExclusiveError("MODEL_ARTIFACT_MISMATCH")
    return digest


def manifest_digest(model: Path, projector: str | None = None) -> str:
    artifact = LocalArtifactIdentity(model.parent, projector).identify(str(model))
    if artifact is None:
        raise ExclusiveError("MODEL_ARTIFACT_UNVERIFIABLE")
    return artifact.manifest_digest
