# SPDX-License-Identifier: AGPL-3.0-only
"""Memory preflight and the parts of a split model."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from pados.exclusive_inference import model_files
from pados.exclusive_inference.config import ExclusiveConfig, ExclusiveError
from pados.exclusive_inference.inventory import Resources
from tests.compute_node.test_split_gguf_identity import part_bytes, write_split

MIB = 2**20


def config_for(model: Path, **change: object) -> ExclusiveConfig:
    runtime = {"executable": str(model.parent / "server.exe"), "model": str(model), **dict(change.pop("runtime", {}))}  # type: ignore[call-overload]
    return ExclusiveConfig.model_validate({"schema": "pados.exclusive-inference.config.v1", "runtime": runtime, **change})


class SizedPath(type(Path())):  # type: ignore[misc]
    """A file whose size is only claimed: no test writes gigabytes."""

    size_mib = 0

    def stat(self, *, follow_symlinks: bool = True) -> SimpleNamespace:  # type: ignore[override]
        return SimpleNamespace(st_size=self.size_mib * MIB)


def sized(path: Path, size_mib: int) -> Path:
    found = SizedPath(path)
    found.size_mib = size_mib
    return found


@pytest.mark.parametrize(("available", "fits"), [(20_000, True), (19_000, False)])
def test_a_large_model_needs_the_ram_that_the_gpu_does_not_hold(tmp_path: Path, available: int, fits: bool) -> None:
    now = Resources(32_000, available, 8_151, 0, 0)
    part = sized(tmp_path / "m.gguf", 23_000)
    result = model_files.estimate(config_for(part), (part,), now)
    assert (result.gpu_share_mib, result.ram_needed_mib, result.fits) == (7_127, 23_000 - 7_127 + 4_096, fits)


def test_an_unknown_or_unused_gpu_holds_nothing(tmp_path: Path) -> None:
    part = sized(tmp_path / "m.gguf", 100)
    unknown = model_files.estimate(config_for(part), (part,), Resources(32_000, 9_000, None, None, None))
    unused = model_files.estimate(config_for(part, runtime={"gpu_layers": 0}), (part,), Resources(32_000, 9_000, 8_151, 0, 0))
    assert unknown.gpu_share_mib == unused.gpu_share_mib == 0


def test_parts_are_checked_before_a_start(tmp_path: Path) -> None:
    paths = write_split(tmp_path)
    assert model_files.model_parts(paths[0]) == tuple(paths)
    with pytest.raises(ExclusiveError, match="^MODEL_PARTS_INVALID$"):
        model_files.model_parts(paths[1])
    paths[1].write_bytes(part_bytes(0, 3))
    with pytest.raises(ExclusiveError, match="^MODEL_PARTS_INVALID$"):
        model_files.model_parts(paths[0])
    paths[1].unlink()
    with pytest.raises(ExclusiveError, match="^MODEL_PART_MISSING$"):
        model_files.model_parts(paths[0])


def test_a_pinned_model_must_match(tmp_path: Path) -> None:
    first = write_split(tmp_path)[0]
    digest = model_files.manifest_digest(first)
    assert model_files.verify_identity(config_for(first)) is None
    assert model_files.verify_identity(config_for(first, runtime={"expected_manifest_digest": digest})) == digest
    with pytest.raises(ExclusiveError, match="^MODEL_ARTIFACT_MISMATCH$"):
        model_files.verify_identity(config_for(first, runtime={"expected_manifest_digest": "sha256:" + "0" * 64}))
