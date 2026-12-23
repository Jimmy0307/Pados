# SPDX-License-Identifier: AGPL-3.0-only
"""One download at a time, started by a person who saw what it is.

``offer``   asks the publisher and says what would arrive, its licence and whether the disk has room. Writes nothing.
``start``   needs the ``offer_id`` that was shown and asks the publisher again: anything else is refused.
``run``     does the work in the calling thread; the web route uses ``start``, the terminal command uses this.
``cancel``  works from another process too. What has arrived is kept, and the same start continues it.

The state is one small file for each download beside the provider setup. A download whose program ended is shown as
interrupted, never as running. Nothing here measures, registers or authorizes a model.
"""
from __future__ import annotations

import re
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.connectivity.storage import StoreLockTimeout, atomic_write_json, read_json, store_lock
from pados.local_intelligence.measurement import ollama_models_dir
from pados.local_intelligence.runtimes import loopback_endpoint
from pados.logging_config import get_logger
from pados.model_downloads.https import Connector, DownloadRefused, connect_public
from pados.model_downloads.offers import GGUF, OLLAMA, Offer, gguf_offer, ollama_offer
from pados.model_downloads.transfer import fetch_file, pull_ollama

RUNNING, DONE, CANCELLED, FAILED, INTERRUPTED = "RUNNING", "DONE", "CANCELLED", "FAILED", "INTERRUPTED"
SCHEMA = "pados.model-download.v1"
SPARE_BYTES = 2 * 1024**3  # the disk is never filled to the brim
BEAT_SECONDS = 1.0
READ_ATTEMPTS = 10
MAX_SHOWN = 20
PLACE = "one-at-a-time"  # held while a download runs, by whichever program runs it; the download holds its own as well
_ID = re.compile(r"[0-9a-f]{16}")
_LOG = get_logger("pados.model_downloads")


class Stopped(Exception):  # noqa: N818 - a person cancelled
    pass


@dataclass(frozen=True)
class Wanted:
    """What a person named: an Ollama model, or an https address with an optional SHA-256."""

    model: str | None = None
    url: str | None = None
    sha256: str | None = None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _load(path: Path) -> dict[str, Any] | None:
    """One record. Windows refuses to open a file in the moment it is replaced, so an unreadable one is tried again."""
    for _ in range(READ_ATTEMPTS):
        found = read_json(path)
        if isinstance(found, dict):
            return found if found.get("schema") == SCHEMA else None
        if not path.exists():
            return None
        time.sleep(0.02)
    return None


class ModelDownloads:
    def __init__(self, settings: Settings, *, connect: Connector = connect_public) -> None:
        self.settings, self.connect = settings, connect
        home = Path(settings.providers_setup_path).resolve().parent
        self.records, self.files = home / "model-downloads", home / "models"

    def shown_folder(self) -> str:
        """Where GGUF files arrive, with ``~`` for the home folder: a paired browser need not learn the account's name."""
        try:
            return str(Path("~") / self.files.relative_to(Path.home()))
        except ValueError:
            return str(self.files)

    # -- what it would be ----------------------------------------------------------------------------------------------
    def _offer(self, wanted: Wanted) -> Offer:
        if (wanted.model is None) == (wanted.url is None):
            raise DownloadRefused("MODEL_NAME_OR_URL_NEEDED", 422)
        if wanted.url is not None:
            return gguf_offer(wanted.url, wanted.sha256, connect=self.connect)
        if loopback_endpoint(self.settings.ollama_base_url) is None:
            raise DownloadRefused("OLLAMA_IS_ON_ANOTHER_COMPUTER")
        return ollama_offer(wanted.model or "", connect=self.connect)

    def _missing(self, offer: Offer) -> int:
        """Bytes that still have to arrive, as far as this program can see them."""
        if offer.kind == GGUF:
            if (self.files / offer.name).exists():
                return 0
            part = self.files / f"{offer.name}.{offer.digest[:12]}.part"
            return offer.size_bytes - min(offer.size_bytes, part.stat().st_size if part.exists() else 0)
        blobs = ollama_models_dir(None) / "blobs"
        return sum(size for digest, size in offer.parts if not (blobs / digest.replace(":", "-")).exists())

    def disk(self, offer: Offer) -> dict[str, Any]:
        """``enough`` is None when Ollama keeps its models in a folder this program does not find."""
        folder = self.files if offer.kind == GGUF else ollama_models_dir(None)
        if offer.kind == OLLAMA and not folder.is_dir():
            return {"needed_bytes": offer.size_bytes, "free_bytes": None, "spare_bytes": SPARE_BYTES, "enough": None}
        place = next(path for path in (folder, *folder.parents) if path.is_dir())
        needed, free = self._missing(offer), shutil.disk_usage(place).free
        return {"needed_bytes": needed, "free_bytes": free, "spare_bytes": SPARE_BYTES, "enough": free >= needed + SPARE_BYTES}

    def offer(self, wanted: Wanted) -> dict[str, Any]:
        found = self._offer(wanted)
        return {**found.view(), "disk": self.disk(found)}

    # -- the record ----------------------------------------------------------------------------------------------------
    def _path(self, download_id: str) -> Path:
        if not _ID.fullmatch(download_id):
            raise DownloadRefused("DOWNLOAD_NOT_FOUND", 404)
        return self.records / f"{download_id}.json"

    def _write(self, download_id: str, record: dict[str, Any]) -> dict[str, Any]:
        made = {**record, "updated_at": _now()}
        atomic_write_json(self._path(download_id), made)
        return made

    def _own_place(self, download_id: str) -> Path:
        return self._path(download_id).with_suffix(".run")

    def _working(self, download_id: str) -> bool:
        """Whether some program runs this download now. The system gives its lock back when that program ends."""
        try:
            with store_lock(self._own_place(download_id), timeout=0.0):
                return False
        except StoreLockTimeout:
            return True

    def _shown(self, record: dict[str, Any]) -> dict[str, Any]:
        state = INTERRUPTED if record["state"] == RUNNING and not self._working(str(record["id"])) else record["state"]
        return {key: value for key, value in {**record, "state": state}.items() if key != "schema"}

    def list_shown(self) -> list[dict[str, Any]]:
        """For the page: without the path of the file and without the account that asked for it."""
        return [{key: value for key, value in item.items() if key not in ("file", "started_by")} for item in self.list()]

    def read(self, download_id: str) -> dict[str, Any]:
        found = _load(self._path(download_id))
        if found is None:
            raise DownloadRefused("DOWNLOAD_NOT_FOUND", 404)
        return self._shown(found)

    def list(self) -> list[dict[str, Any]]:
        found = [_load(path) for path in self.records.glob("*.json")] if self.records.is_dir() else []
        shown = [self._shown(item) for item in found if item is not None]
        return sorted(shown, key=lambda item: str(item["started_at"]), reverse=True)[:MAX_SHOWN]

    # -- doing it ------------------------------------------------------------------------------------------------------
    def _checked(self, wanted: Wanted, offer_id: str) -> Offer:
        offer = self._offer(wanted)
        if offer.offer_id != offer_id:
            raise DownloadRefused("DOWNLOAD_OFFER_CHANGED")
        if self.disk(offer)["enough"] is False:
            raise DownloadRefused("NOT_ENOUGH_DISK_SPACE", 507)
        return offer

    def _begin(self, offer: Offer, by: str) -> tuple[str, dict[str, Any]]:
        download_id = offer.offer_id[:16]
        self._flag(download_id).unlink(missing_ok=True)
        return download_id, self._write(download_id, {
            "schema": SCHEMA, "id": download_id, "kind": offer.kind, "name": offer.name, "source": offer.source,
            "digest": offer.digest, "licence": offer.licence, "size_bytes": offer.size_bytes, "done_bytes": 0,
            "state": RUNNING, "code": None, "compared": None, "started_by": by, "started_at": _now(),
            "file": str(self.files / offer.name) if offer.kind == GGUF else None})

    def _flag(self, download_id: str) -> Path:
        return self._path(download_id).with_suffix(".cancel")

    def _teller(self, download_id: str, record: dict[str, Any], watch: Callable[[int], None]) -> Callable[[int], None]:
        last = [0.0]

        def tell(done: int) -> None:
            if time.monotonic() - last[0] < BEAT_SECONDS:
                return
            last[0] = time.monotonic()
            if self._flag(download_id).exists():
                raise Stopped
            record["done_bytes"] = done
            self._write(download_id, record)
            watch(done)

        return tell

    def _transfer(self, offer: Offer, download_id: str, record: dict[str, Any],
                  watch: Callable[[int], None]) -> dict[str, Any]:
        """Always leaves a final state in the record; only the end of the program itself can prevent that."""
        tell = self._teller(download_id, record, watch)
        try:
            compared = fetch_file(offer, self.files, tell, connect=self.connect) if offer.kind == GGUF \
                else pull_ollama(offer, self.settings.ollama_base_url, tell)
            end = {"state": DONE, "done_bytes": offer.size_bytes, "compared": compared}
        except (Stopped, KeyboardInterrupt):
            end = {"state": CANCELLED}
        except DownloadRefused as exc:
            end = {"state": FAILED, "code": exc.code}
        except Exception as exc:  # noqa: BLE001 - the person must see that it ended
            _LOG.warning("model_download.failed", error_type=type(exc).__name__)
            end = {"state": FAILED, "code": "DOWNLOAD_COULD_NOT_BE_STORED" if isinstance(exc, OSError)
                   else "DOWNLOAD_FAILED"}
        self._flag(download_id).unlink(missing_ok=True)
        return self._shown(self._write(download_id, {**record, **end}))

    def run(self, wanted: Wanted, offer_id: str, *, by: str, watch: Callable[[int], None] = lambda done: None,
            began: Callable[[dict[str, Any]], None] = lambda record: None) -> dict[str, Any]:
        offer = self._checked(wanted, offer_id)
        try:
            with store_lock(self.records / PLACE, timeout=1.0), \
                    store_lock(self._own_place(offer.offer_id[:16]), timeout=1.0):  # a reader may hold it for a moment
                download_id, record = self._begin(offer, by)
                began(self._shown(record))
                return self._transfer(offer, download_id, record, watch)
        except StoreLockTimeout:
            raise DownloadRefused("DOWNLOAD_ALREADY_RUNNING") from None

    def start(self, wanted: Wanted, offer_id: str, *, by: str) -> dict[str, Any]:
        """Run it in the background; answers when it has begun or was refused."""
        ready = threading.Event()
        seen: dict[str, Any] = {}

        def began(record: dict[str, Any]) -> None:
            seen["record"] = record
            ready.set()

        def work() -> None:
            try:
                self.run(wanted, offer_id, by=by, began=began)
            except DownloadRefused as exc:
                seen["refused"] = exc
            except Exception as exc:  # noqa: BLE001 - told to the caller, who still waits
                _LOG.warning("model_download.not_started", error_type=type(exc).__name__)
                seen["refused"] = DownloadRefused("DOWNLOAD_COULD_NOT_BE_STORED", 500)
            finally:
                ready.set()

        threading.Thread(target=work, name="pados-model-download", daemon=True).start()
        ready.wait()
        if "record" not in seen:
            raise seen["refused"]
        return dict(seen["record"])

    def cancel(self, download_id: str) -> dict[str, Any]:
        found = self.read(download_id)
        if found["state"] != RUNNING:
            raise DownloadRefused("DOWNLOAD_NOT_RUNNING")
        self._flag(download_id).touch()
        return found

