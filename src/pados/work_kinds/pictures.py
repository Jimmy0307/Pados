# SPDX-License-Identifier: AGPL-3.0-only
"""Picture files of a project as the input of a step.

``found``     what a request freezes of one file: its path, the digest of the file and of the copy a model would get.
``stored``    writes those copies for one job, after both digests were compared again.
``discard``   removes them when the job ended.
``of_job``    the copies of one job for the model call, each with the digest that was written.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.pictures.contract import MAX_PICTURES, Picture, PictureRefused, verified
from pados.pictures.intake import Received, read_file, receive
from pados.project_knowledge.errors import KnowledgeError
from pados.work_kinds.refusal import InputRefused

FOLDER = "pictures"
_SUFFIX = {"image/png": ".png", "image/jpeg": ".jpg"}


class Levels(Protocol):
    def levels(self, project_id: str, *, document_ids: Sequence[str],
               hashes: Sequence[str]) -> dict[str, DataClassification]: ...


class ProjectPictures:
    def __init__(self, settings: Settings, project_id: str, root: Path, levels: Levels) -> None:
        self._settings, self._project_id, self._root, self._levels = settings, project_id, root, levels

    def _permitted(self, sha256: str, level: DataClassification) -> bool:
        """A file the knowledge base holds under a stricter level stays out; so does every file it can not answer for."""
        try:
            known = self._levels.levels(self._project_id, document_ids=(), hashes=(sha256,))
        except KnowledgeError as exc:
            if exc.code == "KNOWLEDGE_NOT_CONFIGURED":
                return True
            raise
        return sha256 not in known or level.permits(known[sha256])

    def load(self, path: str, level: DataClassification) -> Received:
        try:
            received = receive(self._settings, read_file(self._root, path))
        except PictureRefused as exc:
            raise InputRefused(exc.code, path) from None
        if not self._permitted(received.source_sha256, level):
            raise InputRefused("PICTURE_ABOVE_PROJECT_LEVEL", path)
        return received

    def found(self, path: str, level: DataClassification) -> dict[str, Any]:
        received = self.load(path, level)
        return {"path": path, "sha256": received.source_sha256, "picture_sha256": received.picture.sha256,
                "media_type": received.picture.media_type, "width": received.picture.width,
                "height": received.picture.height}

    def stored(self, folder: Path, chosen: Sequence[Mapping[str, Any]], level: DataClassification) -> list[dict[str, Any]]:
        kept = []
        for number, item in enumerate(chosen, start=1):
            received = self.load(str(item["path"]), level)
            if (received.source_sha256, received.picture.sha256) != (item["sha256"], item["picture_sha256"]):
                raise InputRefused("WORK_PICTURE_CHANGED", str(item["path"]))
            name = f"{number}{_SUFFIX[received.picture.media_type]}"
            (folder / FOLDER).mkdir(exist_ok=True)
            (folder / FOLDER / name).write_bytes(received.picture.data)
            kept.append({**item, "file": name})
        return kept


def discard(inputs_file: Path) -> bool:
    """Remove the copies of one job. Only files with the names that ``stored`` gives are touched, and no link."""
    folder = inputs_file.parent / FOLDER
    if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
        return not folder.exists()
    try:
        for number in range(1, MAX_PICTURES + 1):
            for suffix in _SUFFIX.values():
                (folder / f"{number}{suffix}").unlink(missing_ok=True)
        folder.rmdir()
    except OSError:
        return False
    return True


def of_job(inputs_file: Path) -> tuple[Picture, ...]:
    """Empty for a step without pictures. ``inputs_file`` is the job's own record, written by ``stored``."""
    if not inputs_file.is_file():
        return ()
    given = json.loads(inputs_file.read_text(encoding="utf-8"))
    try:
        return tuple(verified((inputs_file.parent / FOLDER / Path(str(item["file"])).name).read_bytes(),
                              str(item["picture_sha256"])) for item in given.get("pictures") or ())
    except (PictureRefused, OSError):
        raise InputRefused("WORK_PICTURE_CHANGED") from None
