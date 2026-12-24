# SPDX-License-Identifier: AGPL-3.0-only
"""Installing the model behind search by meaning from the page, on top of the existing ``component.install``.

What is fetched is fixed in PADOS: every file has its address, size and SHA-256 there, so nothing comes from the
browser but "yes, this" (the ``offer_id`` of what was shown) and the acceptance of the licences. The component resumes
an unfinished file, checks every hash and cleans up after itself; this module adds the background thread, the progress,
the cancel and a record that survives the server. One download of any kind runs at a time (the place of
``ModelDownloads``). An installation whose program ended is shown as interrupted, never as running.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.connectivity.storage import StoreLockTimeout, atomic_write_json, read_json, store_lock
from pados.logging_config import get_logger
from pados.model_downloads.https import DownloadRefused
from pados.model_downloads.service import (
    BEAT_SECONDS,
    CANCELLED,
    DONE,
    FAILED,
    INTERRUPTED,
    PLACE,
    READ_ATTEMPTS,
    RUNNING,
    Stopped,
)
from pados.operability.background import Began, started_in_background
from pados.project_knowledge.tools import ComponentStatus, SemanticComponent, ToolError, load_tools

SCHEMA = "pados.embedding-install.v1"
NAME = "embedding-install"  # beside the other downloads, but not one of their ``*.json`` ids
_LOG = get_logger("pados.model_downloads")


def _component() -> SemanticComponent:
    return load_tools().models.component()


def offer_id(status: ComponentStatus) -> str:
    """Names exactly the files, sizes, hashes and licences that a person was shown."""
    parts = [[part.kind, part.name, part.version, part.license, part.url, part.bytes, part.sha256] for part in status.parts]
    return hashlib.sha256(json.dumps([status.model, parts], separators=(",", ":")).encode()).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _free(folder: str) -> int | None:
    path = Path(folder)
    place = next((item for item in (path, *path.parents) if item.is_dir()), None)
    return shutil.disk_usage(place).free if place is not None else None


class EmbeddingInstall:
    def __init__(self, settings: Settings, *, component: Callable[[], SemanticComponent] = _component) -> None:
        self.folder = Path(settings.providers_setup_path).resolve().parent / "model-downloads"
        self._component = component
        self._record, self._own = self.folder / f"{NAME}.state", self.folder / f"{NAME}.run"
        self._flag = self.folder / f"{NAME}.cancel"

    # -- what the page shows -------------------------------------------------------------------------------------------
    def view(self) -> dict[str, Any]:
        """Without the folder: a paired browser may look at it."""
        try:
            status = self._component().status()
        except ToolError as exc:
            return {"state": exc.code, "offer": None, "install": self.record()}
        free = _free(status.folder)
        return {"state": status.reason or "INSTALLED", "install": self.record(), "offer": {
            "offer_id": offer_id(status), "model": status.model, "download_bytes": status.download_bytes,
            "unfinished_bytes": status.unfinished_bytes, "installed_bytes": status.installed_bytes,
            "disk": {"needed_bytes": status.room_bytes, "free_bytes": free,
                     "enough": None if free is None else free >= status.room_bytes},
            "parts": [{"kind": part.kind, "name": part.name, "version": part.version, "license": part.license,
                       "source": part.url, "bytes": part.bytes, "sha256": part.sha256} for part in status.parts]}}

    def _load(self) -> dict[str, Any] | None:
        for _ in range(READ_ATTEMPTS):  # Windows refuses to open a file in the moment it is replaced
            found = read_json(self._record)
            if isinstance(found, dict):
                return found if found.get("schema") == SCHEMA else None
            if not self._record.exists():
                return None
            time.sleep(0.02)
        return None

    def record(self) -> dict[str, Any] | None:
        """The last installation from the page, or None."""
        found = self._load()
        if found is None:
            return None
        state = INTERRUPTED if found["state"] == RUNNING and not self._working() else found["state"]
        return {key: value for key, value in {**found, "state": state}.items() if key != "schema"}

    def _working(self) -> bool:
        try:
            with store_lock(self._own, timeout=0.0):
                return False
        except StoreLockTimeout:
            return True

    def _write(self, record: dict[str, Any]) -> dict[str, Any]:
        made = {**record, "updated_at": _now()}
        atomic_write_json(self._record, made)
        return made

    # -- doing it ------------------------------------------------------------------------------------------------------
    def _checked(self, component: SemanticComponent, seen: str) -> ComponentStatus:
        status = component.status()
        if status.reason is None:
            raise DownloadRefused("COMPONENT_ALREADY_INSTALLED")
        if status.reason == "ENGINE_PLATFORM_UNSUPPORTED":
            raise DownloadRefused(status.reason)
        if status.download_bytes + status.unfinished_bytes == 0:
            raise DownloadRefused(status.reason)  # nothing to fetch would repair it, such as a missing Windows library
        if offer_id(status) != seen:
            raise DownloadRefused("DOWNLOAD_OFFER_CHANGED")
        free = _free(status.folder)
        if free is not None and free < status.room_bytes:
            raise DownloadRefused("COMPONENT_DISK_FULL", 507)
        return status

    def _teller(self, record: dict[str, Any], total: int) -> Callable[[str, int, int], None]:
        done: dict[str, int] = {}
        last = [0.0]

        def tell(name: str, received: int, size: int) -> None:
            done[name] = received
            if time.monotonic() - last[0] < BEAT_SECONDS and received < size:
                return
            last[0] = time.monotonic()
            if self._flag.exists():
                raise Stopped
            self._write({**record, "file": name, "done_bytes": min(total, sum(done.values()))})

        return tell

    def _install(self, component: SemanticComponent, record: dict[str, Any]) -> None:
        """Always leaves a final state; only the end of the program itself can prevent that."""
        end: dict[str, Any]
        try:
            component.install(source=None, progress=self._teller(record, int(record["size_bytes"])))
            reason = component.status().reason
            end = {"state": DONE if reason is None else FAILED, "code": reason, "done_bytes": record["size_bytes"]}
        except Stopped:
            end = {"state": CANCELLED}
        except ToolError as exc:
            end = {"state": FAILED, "code": exc.code}
        except Exception as exc:  # noqa: BLE001 - the person must see that it ended
            _LOG.warning("embedding_install.failed", error_type=type(exc).__name__)
            end = {"state": FAILED, "code": "DOWNLOAD_FAILED"}
        self._flag.unlink(missing_ok=True)
        self._write({**record, "done_bytes": (self._load() or record)["done_bytes"], **end})

    def run(self, seen: str, *, began: Began = lambda record: None) -> None:
        """In the calling thread."""
        try:
            component = self._component()
            with store_lock(self.folder / PLACE, timeout=1.0), store_lock(self._own, timeout=1.0):
                status = self._checked(component, seen)
                self._flag.unlink(missing_ok=True)
                record = self._write({
                    "schema": SCHEMA, "model": status.model, "state": RUNNING, "code": None, "file": None, "done_bytes": 0,
                    "size_bytes": status.download_bytes + status.unfinished_bytes, "started_at": _now()})
                began({key: value for key, value in record.items() if key != "schema"})
                self._install(component, record)
        except StoreLockTimeout:
            raise DownloadRefused("DOWNLOAD_ALREADY_RUNNING") from None
        except ToolError as exc:
            raise DownloadRefused(exc.code) from None

    def start(self, seen: str) -> dict[str, Any]:
        """Run it in the background; answers when it has begun or was refused."""
        try:
            return started_in_background(lambda began: self.run(seen, began=began), "pados-embedding-install")
        except DownloadRefused:
            raise
        except Exception as exc:  # noqa: BLE001 - the caller waits for an answer
            _LOG.warning("embedding_install.not_started", error_type=type(exc).__name__)
            raise DownloadRefused("DOWNLOAD_COULD_NOT_BE_STORED", 500) from None

    def cancel(self) -> dict[str, Any]:
        found = self.record()
        if found is None or found["state"] != RUNNING:
            raise DownloadRefused("DOWNLOAD_NOT_RUNNING")
        self._flag.touch()
        return found
