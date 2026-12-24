# SPDX-License-Identifier: AGPL-3.0-only
"""Verifiable identity of a local model artifact (one file, or a split GGUF) that a runtime loads by PATH and reports no digest for.

Some runtimes (e.g. a llama.cpp server) report which file they serve, but no content digest. PADOS then derives the
identity itself, from the bytes, and only for files inside an operator-configured artifact root:

    layer digest    = sha256(file bytes), one layer per file, in part order
    manifest digest = sha256(canonical JSON {"schema", "media_type", "layers": [{"digest", "size_bytes"}]})

The identity is content-addressed (file name, path and timestamps are not part of it), deterministic and reproducible
by anyone holding the file (``sha256sum`` plus the canonical manifest below). No digest is ever fabricated: a path
outside the root, a relative path (the runtime's working directory is unknown), a link, a non-regular file, a file
without the format's magic bytes, a split model with a missing, foreign or misnumbered part (each part's own header is
checked, not only its name), a file that changed while the model was hashed or any I/O failure gives ``None``, and a binding that needs the digest is then ``MODEL_ARTIFACT_NOT_PRESENT`` (fail closed).

Reads only: the configured root's files, by the path the runtime reported. Nothing is written, moved or downloaded.
Hashes are cached by (resolved path, size, modification time, status-change time, inode, device), so a
re-observation re-reads nothing unless the file changed; the cache is bounded. The open file is re-stat'ed after
hashing and must still carry the same key (otherwise ``None``).
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from pados.compute_node.gguf import GGUF_MAGIC, GgufError, check_split_part, split_parts

ARTIFACT_MANIFEST_SCHEMA = "pados.local-artifact-manifest.v1"
GGUF_MEDIA_TYPE = "application/x-gguf"
MAX_REPORTED_PATH = 1024
_CHUNK = 1 << 20
_CACHE_LIMIT = 64


@dataclass(frozen=True)
class LocalArtifact:
    manifest_digest: str  # sha256:<hex> of the canonical manifest
    layer_digest: str  # sha256:<hex> of the file bytes (of the first part when the model is split)
    size_bytes: int  # of all files
    layers: tuple[tuple[str, int], ...] = ()  # (digest, size) of every file, in part order, then the projector


def manifest_digest_of(layers: tuple[tuple[str, int], ...], projector: tuple[str, int] | None = None) -> str:
    """The canonical manifest digest of a local artifact (reproducible without PADOS).

    ``projector`` is the file with which the model sees pictures. It is named apart from the parts of the model, so
    that the same model without one keeps its digest and another projector gives another one."""
    document: dict[str, object] = {"schema": ARTIFACT_MANIFEST_SCHEMA, "media_type": GGUF_MEDIA_TYPE,
                                   "layers": [{"digest": digest, "size_bytes": size} for digest, size in layers]}
    if projector is not None:
        document["projector"] = {"digest": projector[0], "size_bytes": projector[1]}
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def manifest_digest_for(layer_digest: str, size_bytes: int) -> str:
    """The canonical manifest digest of a single-file artifact."""
    return manifest_digest_of(((layer_digest, size_bytes),))


_CacheKey = tuple[str, int, int, int, int, int]
_cache: dict[_CacheKey, str] = {}  # file -> layer digest
_cache_lock = threading.Lock()


class LocalArtifactIdentity:
    """Derives ``LocalArtifact`` identities for files under ONE operator-configured root (absolute path).

    ``projector`` is the one file the operator named for pictures. The runtime does not report it."""

    def __init__(self, root: str | Path, projector: str | Path | None = None) -> None:
        path, seeing = Path(root), Path(projector) if projector is not None else None
        if not path.is_absolute() or (seeing is not None and not seeing.is_absolute()):
            raise ValueError("ARTIFACT_ROOT_MUST_BE_ABSOLUTE")
        self.root = path.resolve()
        self.projector = seeing

    def identify(self, reported_path: object) -> LocalArtifact | None:
        """The identity of the file a runtime reported it serves, or ``None`` (never a guessed digest)."""
        if not isinstance(reported_path, str) or not reported_path or len(reported_path) > MAX_REPORTED_PATH \
                or "\x00" in reported_path:
            return None
        candidate = Path(reported_path)
        if not candidate.is_absolute() or candidate.suffix.lower() != ".gguf":
            return None
        try:
            parts = split_parts(candidate)
            hashed = [self._layer(path, index, len(parts), self.root) for index, path in enumerate(parts)]
            if self.projector is not None:
                hashed.append(self._layer(self.projector, 0, 1, self.projector.parent.resolve()))
            # Hashing a large model takes minutes: every part must still be the file that was hashed.
            if any(not _same_file(Path(key[0]), key) for key, _ in hashed):
                return None
        except (OSError, ValueError, RuntimeError):
            return None
        layers = tuple((digest, key[1]) for key, digest in hashed)
        own, seeing = (layers, None) if self.projector is None else (layers[:-1], layers[-1])
        return LocalArtifact(manifest_digest=manifest_digest_of(own, seeing), layer_digest=layers[0][0],
                             size_bytes=sum(size for _, size in layers), layers=layers)

    @staticmethod
    def _layer(path: Path, index: int, count: int, root: Path) -> tuple[_CacheKey, str]:
        """The signature and digest of one file; raises for anything that is not a verified part of this model."""
        if stat.S_ISLNK(path.lstat().st_mode):
            raise ValueError("ARTIFACT_IS_A_LINK")
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root) or not stat.S_ISREG(resolved.stat().st_mode):
            raise ValueError("ARTIFACT_OUTSIDE_ROOT")
        with resolved.open("rb") as handle:
            key = _signature(resolved, os.fstat(handle.fileno()))
            if count > 1:
                check_split_part(handle, index, count)
                handle.seek(0)
            with _cache_lock:
                cached = _cache.get(key)
            if cached is not None:
                return key, cached
            digest = _hash_handle(handle, key[1])
            after = _signature(resolved, os.fstat(handle.fileno()))  # re-stat the OPEN file (red-team F-2)
        if digest is None or after != key:
            raise GgufError("ARTIFACT_CHANGED_OR_INVALID")
        with _cache_lock:
            if len(_cache) >= _CACHE_LIMIT:
                _cache.pop(next(iter(_cache)))
            _cache[key] = digest
        return key, digest


def _signature(path: Path, observed: os.stat_result) -> _CacheKey:
    """Everything a stat tells about the file's identity and content version (size, mtime, ctime, inode, device).
    On POSIX ``st_ctime_ns`` cannot be set by ``utime``, so an in-place rewrite that restores the mtime still changes
    the key; on Windows it is the creation time, which leaves that case to write protection of the root."""
    return (str(path), observed.st_size, observed.st_mtime_ns, observed.st_ctime_ns, observed.st_ino, observed.st_dev)


def _same_file(path: Path, key: _CacheKey) -> bool:
    """The path still names the opened file, unchanged in size and mtime (Windows reports ``st_ctime`` differently
    through a path and a handle, so it is compared only between handle observations)."""
    current = path.stat()
    return (current.st_size, current.st_mtime_ns, current.st_ino, current.st_dev) == (key[1], key[2], key[4], key[5])


def _hash_handle(handle: BinaryIO, expected_size: int) -> str | None:
    digest = hashlib.sha256()
    size = 0
    head = handle.read(len(GGUF_MAGIC))
    if head != GGUF_MAGIC:
        return None
    digest.update(head)
    size += len(head)
    while chunk := handle.read(_CHUNK):
        digest.update(chunk)
        size += len(chunk)
    if size != expected_size:
        return None
    return "sha256:" + digest.hexdigest()
