# SPDX-License-Identifier: AGPL-3.0-only
"""Split GGUF identity: every part is verified by its own header, and any doubt gives no identity."""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

from pados.compute_node import artifact_identity
from pados.compute_node.artifact_identity import LocalArtifactIdentity, manifest_digest_for, manifest_digest_of


def _string(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def part_bytes(index: int, count: int, payload: bytes = b"weights", *, magic: bytes = b"GGUF") -> bytes:
    tokens = b"".join(_string(item) for item in ("a", "bc"))
    pairs = [_string("general.name") + struct.pack("<I", 8) + _string("tiny"),
             _string("tokenizer.tokens") + struct.pack("<IIQ", 9, 8, 2) + tokens,
             _string("tokenizer.scores") + struct.pack("<IIQ", 9, 6, 2) + struct.pack("<ff", 0.5, 1.5),
             _string("split.no") + struct.pack("<IH", 2, index),
             _string("split.count") + struct.pack("<IH", 2, count)]
    return magic + struct.pack("<IQQ", 3, 1, len(pairs)) + b"".join(pairs) + payload


def write_split(root: Path, count: int = 3) -> list[Path]:
    paths = [root / f"tiny-{index + 1:05d}-of-{count:05d}.gguf" for index in range(count)]
    for index, path in enumerate(paths):
        path.write_bytes(part_bytes(index, count, f"weights-{index}".encode()))
    return paths


def test_all_parts_are_the_identity(tmp_path: Path) -> None:
    paths = write_split(tmp_path)
    artifact = LocalArtifactIdentity(tmp_path).identify(str(paths[0]))
    layers = tuple(("sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_size) for path in paths)
    assert artifact is not None
    assert artifact.layers == layers
    assert artifact.manifest_digest == manifest_digest_of(layers)
    assert artifact.size_bytes == sum(size for _, size in layers)


def test_a_single_file_keeps_its_digest(tmp_path: Path) -> None:
    path = tmp_path / "one.gguf"
    path.write_bytes(b"GGUF" + b"x" * 100)
    artifact = LocalArtifactIdentity(tmp_path).identify(str(path))
    assert artifact is not None
    assert artifact.manifest_digest == manifest_digest_for(artifact.layer_digest, 104)


def test_the_projector_belongs_to_the_identity(tmp_path: Path) -> None:
    model, seeing = tmp_path / "one.gguf", tmp_path / "other-folder" / "mmproj.gguf"
    model.write_bytes(b"GGUF" + b"x" * 100)
    seeing.parent.mkdir()
    seeing.write_bytes(b"GGUF first")
    alone, first = (LocalArtifactIdentity(tmp_path, one).identify(str(model)) for one in (None, seeing))
    assert alone is not None and first is not None and first.manifest_digest != alone.manifest_digest
    assert first.layer_digest == alone.layer_digest and first.size_bytes == 104 + 10
    seeing.write_bytes(b"GGUF second one")
    swapped = LocalArtifactIdentity(tmp_path, seeing).identify(str(model))
    assert swapped is not None and swapped.manifest_digest not in {alone.manifest_digest, first.manifest_digest}
    seeing.unlink()
    assert LocalArtifactIdentity(tmp_path, seeing).identify(str(model)) is None  # no doubt becomes an identity
    with pytest.raises(ValueError, match="ABSOLUTE"):
        LocalArtifactIdentity(tmp_path, "mmproj.gguf")


def test_a_changed_part_changes_the_identity(tmp_path: Path) -> None:
    paths = write_split(tmp_path)
    identity = LocalArtifactIdentity(tmp_path)
    before = identity.identify(str(paths[0]))
    paths[2].write_bytes(part_bytes(2, 3, b"other weights"))
    after = identity.identify(str(paths[0]))
    assert before is not None and after is not None and before.manifest_digest != after.manifest_digest


@pytest.mark.parametrize("damage", ["missing", "swapped", "other_count", "not_gguf", "truncated"])
def test_a_part_that_does_not_verify_gives_no_identity(tmp_path: Path, damage: str) -> None:
    paths = write_split(tmp_path)
    if damage == "missing":
        paths[1].unlink()
    elif damage == "swapped":
        paths[1].write_bytes(part_bytes(2, 3))
    elif damage == "other_count":
        paths[1].write_bytes(part_bytes(1, 4))
    elif damage == "not_gguf":
        paths[1].write_bytes(part_bytes(1, 3, magic=b"XXXX"))
    else:
        paths[1].write_bytes(part_bytes(1, 3)[:40])
    assert LocalArtifactIdentity(tmp_path).identify(str(paths[0])) is None


def test_only_the_first_part_starts_a_model(tmp_path: Path) -> None:
    paths = write_split(tmp_path)
    assert LocalArtifactIdentity(tmp_path).identify(str(paths[1])) is None


def test_a_linked_part_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    paths = write_split(root)
    outside = tmp_path / "outside.gguf"
    outside.write_bytes(paths[1].read_bytes())
    paths[1].unlink()
    try:
        paths[1].symlink_to(outside)
    except OSError:
        outside.replace(paths[1])
        paths[1].write_bytes(b"GGUF")  # links need a privilege here; a damaged part must be refused as well
    assert LocalArtifactIdentity(root).identify(str(paths[0])) is None


def test_a_part_that_changes_while_another_is_hashed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = write_split(tmp_path)
    original = artifact_identity._hash_handle

    def hash_then_change(handle: object, size: int) -> str | None:
        digest = original(handle, size)  # type: ignore[arg-type]
        if str(getattr(handle, "name", "")).endswith("00003-of-00003.gguf"):
            paths[0].write_bytes(part_bytes(0, 3, b"changed after it was hashed"))
        return digest

    monkeypatch.setattr(artifact_identity, "_hash_handle", hash_then_change)
    assert LocalArtifactIdentity(tmp_path).identify(str(paths[0])) is None
