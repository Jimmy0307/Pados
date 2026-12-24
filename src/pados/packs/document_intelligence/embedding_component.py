# SPDX-License-Identifier: AGPL-3.0-only
"""The optional component behind semantic search: a pinned engine and a pinned multilingual model.

Neither is part of the release package. A person installs both with one explicit command, from the pinned addresses or
from a folder; every file must have the size and SHA-256 written here. Everything lives below the model folder::

    <model folder>/<pin id>/            the model files
    <model folder>/engine-<digest>/     the unpacked engine
    <model folder>/embedding.sbom.cdx.json
    <model folder>/.downloads/          unfinished downloads, reused by the next attempt

A folder gets its final name only after the verification, so an interrupted installation is never used.
"""
from __future__ import annotations

import os
import platform
import shutil
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import httpx

from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.identity.private_folders import new_private_folder, private_temporary_folder
from pados.lifecycle.atomic_replace import replace_with_retry
from pados.packs.document_intelligence import engine_bundle
from pados.packs.document_intelligence.engine_bundle import EngineError
from pados.packs.document_intelligence.model_pin import ModelFile, ModelPin, ModelRole, TextRecipe, verify_model_dir
from pados.packs.document_intelligence.pinned_download import (
    DownloadError,
    PinnedFile,
    Progress,
    download,
    part_path,
    take_from_folder,
)
from pados.project_knowledge.tools import ComponentPart, ComponentStatus, ToolError
from pados.release.sbom import Component, SbomInputs, build_cyclonedx, pypi_purl, render

PYTHON: Final = (3, 12)  # the engine's wheels are built for exactly this interpreter
SPARE_BYTES: Final = 256 * 1024 * 1024
SBOM: Final = "embedding.sbom.cdx.json"
REFUSED_TEXTS: Final = "texts-that-end-the-model.json"  # written by ``pados.packs.knowledge.refused_texts``
_DOWNLOADS: Final = ".downloads"
_TRASH: Final = ".removed-"
_NEW: Final = ".new-"
_PYPI: Final = "https://files.pythonhosted.org/packages/"

# Revision and hashes read on 2026-12-24 from the Hugging Face API (the LFS SHA-256 of the publisher's repository) and
# confirmed by a download. Chosen by scripts/benchmarks/embedding_model_benchmark.py, see docs/product/KNOWLEDGE_BASE.md.
MODEL: Final = ModelPin(
    pin_id="arctic-embed-m-v2-int8", role=ModelRole.EMBEDDING, engine="onnx",
    model_name="Snowflake/snowflake-arctic-embed-m-v2.0", source_repo="Snowflake/snowflake-arctic-embed-m-v2.0",
    revision="95c2741480856aa9666782eb4afe11959938017f", license_spdx="Apache-2.0",
    license_source="Snowflake/snowflake-arctic-embed-m-v2.0@95c2741480856aa9666782eb4afe11959938017f README.md",
    files=(ModelFile(path="onnx/model_int8.onnx", size=310916060,
                     sha256="03d923bb1850ebdccb068e2f3abd8aa43fe81c50d07d037ef103fe3d0fb78e3b"),
           ModelFile(path="tokenizer.json", size=17083009,
                     sha256="f1cc44ad7faaeec47241864835473fd5403f2da94673f3f764a77ebcb0a803ec")),
    recipe=TextRecipe(model_file="onnx/model_int8.onnx", tokenizer_file="tokenizer.json", pooling="cls",
                      query_prefix="query: ", max_tokens=512, pad_id=1, pad_token="<pad>"),
    dimension=768, max_batch=4, max_input_chars=2000, timeout_seconds=120.0, threads=4, max_ram_mb=1536)


@dataclass(frozen=True)
class Wheel:
    project: str
    version: str
    license: str
    file: PinnedFile


@dataclass(frozen=True)
class Engine:
    tree_sha256: str
    unpacked_bytes: int
    wheels: tuple[Wheel, ...]


def _wheel(project: str, version: str, license_id: str, place: str, size: int, sha256: str) -> Wheel:
    name = place.rpartition("/")[2]
    return Wheel(project, version, license_id, PinnedFile(name, _PYPI + place, size, sha256))


_NUMPY = "BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0"
# SHA-256 as published by the PyPI JSON API on 2026-12-24 and confirmed by a download. ONNX Runtime also declares
# protobuf, packaging and flatbuffers, and Tokenizers huggingface-hub; inference imports none of them.
ENGINES: Final[dict[str, Engine]] = {
    "win32-x64": Engine("c6143e12a2e73e97c04accd22a602a60ac0f06e9dca88fc0be28cebf6079447f", 100738328, (
        _wheel("numpy", "2.5.5", _NUMPY,
               "d1/71/b1ce51834c21020d189332979d38ba7350eb6cd7ca8c8ec424a663b0ca6f/numpy-2.5.5-cp312-cp312-win_amd64.whl",
               12580189, "919eb420662b0b4ba34889df503f3d5329775b0c1d5f7e5f5af4fba8315b1e30"),
        _wheel("onnxruntime", "1.32.0", "MIT",
               "a9/3e/27039badc39a1b01628b6b40b1ff1bf4a886e6dfb2f311c483606b7c86f7/"
               "onnxruntime-1.32.0-cp312-cp312-win_amd64.whl",
               16698767, "efe7456952c243a05a53d5b8732953625144642c2f3989094277f6217f0c0c40"),
        _wheel("tokenizers", "0.23.3", "Apache-2.0",
               "d1/6c/24f074c9a0efb98e61b20aafe6b2641922d5db24e447d5d6daffd9e17555/"
               "tokenizers-0.23.3-cp310-abi3-win_amd64.whl",
               2872101, "1f0823bb00c5fdc98e487354d54dd55a03848d61a1a0bf29a68c77f24f3b26c3"))),
    "linux-x64": Engine("de627a15ca796f0c788c27903425ee435864d06f4e761eea5f502eeff6312fc4", 140177581, (
        _wheel("numpy", "2.5.5", _NUMPY,
               "99/61/522b973ba38987b22a4a71beaed2ea6ac9fd4f687baaa2bc9a45100625e0/"
               "numpy-2.5.5-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
               15720599, "704d819265e5d1064d932968e9ee85fff2103ccc78c05b878c06943ba27b8507"),
        _wheel("onnxruntime", "1.32.0", "MIT",
               "a3/81/55845186c20cba59f614991f4065dea148e48eeb9749893768c85ce64327/"
               "onnxruntime-1.32.0-cp312-cp312-manylinux_2_28_x86_64.whl",
               27780211, "99e1074c4b2197accd5073052a465361be17b89c093b8ffb6e6bd8f986c52df8"),
        _wheel("tokenizers", "0.23.3", "Apache-2.0",
               "3a/40/6706b82693715581457c6d5423eaa7faae576bb0526c5738a57085eb4449/"
               "tokenizers-0.23.3-cp310-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
               3396193, "376851d22bcf9d650a5c3090bb83e6cf9e895fbf0595369fa4cd43c1f69b5f87"))),
}


def this_platform() -> str | None:
    """The key of ``ENGINES`` for this interpreter, or ``None``: a wheel for another one would not load."""
    if sys.version_info[:2] != PYTHON or sys.implementation.name != "cpython":
        return None
    if platform.machine().lower() not in {"amd64", "x86_64"}:
        return None
    if sys.platform == "win32":
        return "win32-x64"
    return "linux-x64" if sys.platform.startswith("linux") and platform.libc_ver()[0] == "glibc" else None


def model_files(pin: ModelPin) -> tuple[PinnedFile, ...]:
    base = f"https://huggingface.co/{pin.source_repo}/resolve/{pin.revision}/"
    return tuple(PinnedFile(item.path, base + item.path, item.size, item.sha256) for item in pin.files)


def component_sbom(pin: ModelPin, engine: Engine | None, *, timestamp: str) -> bytes:
    """CycloneDX inventory of what this installation downloaded."""
    items = [Component("pypi", wheel.project, wheel.version, pypi_purl(wheel.project, wheel.version),
                       pypi_purl(wheel.project, wheel.version), wheel.license, (("SHA-256", wheel.file.sha256),),
                       wheel.file.url, "required") for wheel in (engine.wheels if engine else ())]
    for item in model_files(pin):
        purl = f"pkg:huggingface/{pin.source_repo}@{pin.revision}#{item.name}"
        items.append(Component("huggingface", f"{pin.source_repo}/{item.name}", pin.revision, purl, purl,
                               pin.license_spdx, (("SHA-256", item.sha256),), item.url, "required"))
    ref = f"pkg:generic/pados-embedding@{pin.pin_id}"
    root = Component("generic", "pados-embedding", pin.pin_id, ref, ref)
    return render(build_cyclonedx(SbomInputs(root, tuple(items), tuple(item.bom_ref for item in items), ()),
                                  timestamp=timestamp))


class EmbeddingComponent:
    """Status, installation and removal below ``root``. ``engines`` and ``transport`` are replaced by tests only."""

    def __init__(self, root: Path, *, pin: ModelPin = MODEL, engines: dict[str, Engine] | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.root, self.pin, self._transport = root, pin, transport
        self._engine = (ENGINES if engines is None else engines).get(this_platform() or "")
        self._checked: tuple[tuple[int, int], str | None] | None = None
        self._checked_model: tuple[tuple[tuple[int, int, int], ...], str | None] | None = None

    # -- places ---------------------------------------------------------------------------------------------------
    @property
    def model_folder(self) -> Path:
        return self.root / self.pin.pin_id

    @property
    def engine_folder(self) -> Path:
        return self.root / f"engine-{self._engine.tree_sha256[:12] if self._engine else 'none'}"

    # -- state ----------------------------------------------------------------------------------------------------
    def _verified_engine(self) -> str | None:
        """Hashing the engine takes a moment, so the answer is kept while the folder is the same one. The worker
        verifies once more, right before its first import."""
        try:
            info = self.engine_folder.lstat()
        except OSError:
            return "ENGINE_NOT_INSTALLED"
        identity = (info.st_ino, info.st_mtime_ns)
        if self._checked is None or self._checked[0] != identity:
            assert self._engine is not None
            try:
                same = engine_bundle.tree_state(self.engine_folder).digest == self._engine.tree_sha256
            except (EngineError, OSError):
                same = False
            self._checked = (identity, None if same else "ENGINE_FILES_CHANGED")
        return self._checked[1]

    def model_unavailable(self) -> str | None:
        """The verification of the model files, repeated only after a file changed."""
        try:
            infos = [self.model_folder.joinpath(*item.path.split("/")).lstat() for item in self.pin.files]
        except OSError:
            return verify_model_dir(self.pin, self.model_folder)
        identity = tuple((info.st_ino, info.st_size, info.st_mtime_ns) for info in infos)
        if self._checked_model is None or self._checked_model[0] != identity:
            self._checked_model = (identity, verify_model_dir(self.pin, self.model_folder))
        return self._checked_model[1]

    def engine_unavailable(self) -> str | None:
        if engine_bundle.installed_elsewhere():
            return None
        if self._engine is None:
            return "ENGINE_PLATFORM_UNSUPPORTED"
        reason = self._verified_engine()
        if reason is None and engine_bundle.runtime_library_missing():
            return "ENGINE_NEEDS_VC_RUNTIME"
        return reason

    def bundle(self) -> tuple[Path, str] | None:
        """The engine's folder and the digest it must have, for the worker that loads it; ``None`` when the
        environment provides the engine. This process never loads it."""
        if engine_bundle.installed_elsewhere():
            return None
        if self._engine is None:
            raise EngineError("ENGINE_PLATFORM_UNSUPPORTED")
        return self.engine_folder, self._engine.tree_sha256

    def _wanted(self) -> tuple[list[PinnedFile], list[PinnedFile]]:
        """(engine files, model files) that are not installed yet."""
        reason = self.engine_unavailable()
        wheels = [wheel.file for wheel in self._engine.wheels] if self._engine and reason in {
            "ENGINE_NOT_INSTALLED", "ENGINE_FILES_CHANGED"} else []
        model = list(model_files(self.pin)) if self.model_unavailable() else []
        return wheels, model

    def _unfinished(self, item: PinnedFile) -> int:
        try:
            return min(part_path(self.root / _DOWNLOADS, item).lstat().st_size, item.size)
        except OSError:
            return 0

    def _parts(self) -> tuple[ComponentPart, ...]:
        wheels = self._engine.wheels if self._engine else ()
        return (*(ComponentPart("ENGINE", wheel.project, wheel.version, wheel.license, wheel.file.url, wheel.file.size,
                                wheel.file.sha256) for wheel in wheels),
                *(ComponentPart("MODEL", item.name, self.pin.revision, self.pin.license_spdx, item.url, item.size,
                                item.sha256) for item in model_files(self.pin)))

    def status(self) -> ComponentStatus:
        engine, files = self.engine_unavailable(), self.model_unavailable()
        wheels, model = self._wanted()
        unfinished = sum(self._unfinished(item) for item in (*wheels, *model))
        elsewhere = engine is None and not self.engine_folder.is_dir()
        unpacked = 0 if elsewhere or self._engine is None else self._engine.unpacked_bytes
        return ComponentStatus(
            model=self.pin.pin_id, reason=engine or files,
            engine=engine or ("PROVIDED_BY_ENVIRONMENT" if elsewhere else "INSTALLED"), files=files or "INSTALLED",
            folder=str(self.root), download_bytes=sum(item.size for item in (*wheels, *model)) - unfinished,
            unfinished_bytes=unfinished, installed_bytes=unpacked + sum(item.size for item in self.pin.files),
            parts=self._parts(), room_bytes=self._room(wheels, model))

    # -- installation -----------------------------------------------------------------------------------------------
    def _receive(self, item: PinnedFile, source: Path | None, progress: Progress) -> Path:
        folder = self.root / _DOWNLOADS
        folder.mkdir(parents=True, exist_ok=True)
        if folder.is_symlink():
            raise DownloadError("COMPONENT_FOLDER_UNSAFE")
        if source is not None:
            return take_from_folder(item, source, folder, progress)
        return download(item, folder, progress, transport=self._transport)

    def _publish(self, staged: Path, target: Path) -> None:
        if target.is_symlink() or target.exists():
            self._discard(target)  # it failed the verification, otherwise it would not be installed again
        replace_with_retry(staged, target)

    def _install_engine(self, wheels: list[PinnedFile], source: Path | None, progress: Progress) -> None:
        assert self._engine is not None
        received = [self._receive(item, source, progress) for item in wheels]
        with private_temporary_folder(_NEW, self.root) as staging:
            staged = Path(staging, "e")
            staged.mkdir()
            engine_bundle.unpack(received, staged)
            if engine_bundle.tree_state(staged).digest != self._engine.tree_sha256:
                raise EngineError("ENGINE_FILES_CHANGED")
            self._publish(staged, self.engine_folder)

    def _install_model(self, files: list[PinnedFile], source: Path | None, progress: Progress) -> None:
        received = [self._receive(item, source, progress) for item in files]  # all of them, so a complete one is kept
        with private_temporary_folder(_NEW, self.root) as staging:
            staged = Path(staging, "m")
            for item, part in zip(files, received, strict=True):
                target = staged.joinpath(*item.name.split("/"))
                target.parent.mkdir(parents=True, exist_ok=True)
                replace_with_retry(part, target)
            if reason := verify_model_dir(self.pin, staged):
                raise DownloadError(reason)
            self._publish(staged, self.model_folder)

    def _room(self, wheels: list[PinnedFile], model: list[PinnedFile]) -> int:
        unpacked = self._engine.unpacked_bytes if wheels and self._engine else 0
        return sum(item.size for item in (*wheels, *model)) + unpacked + SPARE_BYTES if wheels or model else 0

    def _assert_room(self, wheels: list[PinnedFile], model: list[PinnedFile]) -> None:
        if shutil.disk_usage(self.root).free < self._room(wheels, model):
            raise DownloadError("COMPONENT_DISK_FULL")

    def install(self, *, source: Path | None, progress: Progress) -> None:
        """Bring what is missing. Only an explicit action of a person may call this."""
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with store_lock(self.root / "embedding", timeout=1.0):
                if (reason := self.engine_unavailable()) == "ENGINE_PLATFORM_UNSUPPORTED":
                    raise EngineError(reason)
                wheels, model = self._wanted()
                self._assert_room(wheels, model)
                if wheels:
                    self._install_engine(wheels, source, progress)
                if model:
                    self._install_model(model, source, progress)
                stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                engine = self._engine if self.engine_folder.is_dir() else None  # else the environment provides it
                (self.root / SBOM).write_bytes(component_sbom(self.pin, engine, timestamp=stamp))
                self._sweep()
        except (DownloadError, EngineError) as exc:
            raise ToolError(exc.code) from None
        except StoreLockTimeout:
            raise ToolError("COMPONENT_BUSY") from None
        except OSError:
            raise ToolError("COMPONENT_FOLDER_UNWRITABLE") from None

    # -- removal ----------------------------------------------------------------------------------------------------
    def _discard(self, folder: Path) -> None:
        """Take the folder away under another name first: it is then gone at once or, when it is in use, untouched."""
        if folder.is_symlink():
            raise DownloadError("COMPONENT_FOLDER_UNSAFE")
        trash = new_private_folder(_TRASH, self.root)
        try:
            os.replace(folder, trash / "x")
        except OSError:
            trash.rmdir()
            raise DownloadError("COMPONENT_IN_USE") from None
        shutil.rmtree(trash, ignore_errors=True)

    def _sweep(self) -> None:
        """What a stopped installation or removal left behind. Called with the lock held."""
        for leftover in (self.root / _DOWNLOADS, *self.root.glob(_NEW + "*"), *self.root.glob(_TRASH + "*")):
            if not leftover.is_symlink():
                shutil.rmtree(leftover, ignore_errors=True)

    def remove(self) -> None:
        """Delete the engine, the model and unfinished downloads. Vectors in the database and every other file stay."""
        if not self.root.is_dir():
            return
        try:
            with store_lock(self.root / "embedding", timeout=1.0):
                for folder in (self.engine_folder, self.model_folder):
                    if folder.is_symlink() or folder.exists():
                        self._discard(folder)
                self._sweep()
                for name in (SBOM, REFUSED_TEXTS):
                    (self.root / name).unlink(missing_ok=True)
        except DownloadError as exc:
            raise ToolError(exc.code) from None
        except StoreLockTimeout:
            raise ToolError("COMPONENT_BUSY") from None
        except OSError:
            raise ToolError("COMPONENT_FOLDER_UNWRITABLE") from None
