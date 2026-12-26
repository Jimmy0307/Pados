# SPDX-License-Identifier: AGPL-3.0-only
"""The buttons of the Models page around ``pados model measure``, ``register`` and ``revoke``.

Each one calls what the command calls. The page names a provider and a model that PADOS itself found on this computer, a
finished measurement by its id, or an authorized model; never a path or an address. Measuring runs in the background,
holds the GPU alone through the reservation book, and is refused, not queued, while anything else uses the GPU. Its
record survives the server: a measurement whose program ended is shown as interrupted, never as running.

NOTHING HERE AUTHORIZES A MODEL. That stays a command of a person at a terminal
(docs/architecture/MEASURED_CAPABILITY_EXECUTION_CONTRACT.md). Revoking only takes rights away.
"""
from __future__ import annotations

import contextlib
import re
import shutil
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from pados.cli.model import ModelCommandError, _missing_settings, register_report, revoke_model
from pados.cli.model_measure import MEASURE_SECONDS, measurement_target, provider_entry
from pados.compute_node.line_stream import CancelToken
from pados.config import Settings
from pados.connectivity.storage import StoreLockTimeout, atomic_write_json, read_json, store_lock
from pados.local_intelligence.benchmark import BenchmarkRefused
from pados.local_intelligence.catalog_store import CatalogStoreError
from pados.local_intelligence.measurement import REPORT_FILE, MeasurementTarget, directory_name, measure
from pados.local_intelligence.profile_builder import EvidenceRefused
from pados.logging_config import get_logger
from pados.model_measurements.ollama_store import with_folder
from pados.operability.background import Began, started_in_background
from pados.providers.setup import SetupError
from pados.runtime_plane.capacity import exclusive_session_active, reservation_book
from pados.runtime_plane.models import MEASURE, REGISTER, earlier_permission, measurements_dir, reports
from pados.runtime_plane.reservations import EXCLUSIVE_ACTIVE, QUEUE_FULL, QUEUE_TIMEOUT, Demand, ReservationRefused

SCHEMA = "pados.model-measurement-run.v1"
RUNNING, DONE, CANCELLED, FAILED, INTERRUPTED = "RUNNING", "DONE", "CANCELLED", "FAILED", "INTERRUPTED"
PHASES = ("latency", "quality", "context", "memory", "determinism", "concurrency", "timeout", "reload")
READ_ATTEMPTS = 5
WAIT_SECONDS = 0.5  # the GPU is free now or the person is told; a measurement never waits in the queue
MAX_NAMED = 20
_FOLDER = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}--[A-Za-z0-9_.-]{1,80}--\d{8}T\d{6}Z$")  # what ``directory_name`` makes
_CODE = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
_LOG = get_logger("pados.model_measurements")
Rows = Callable[[], list[dict[str, Any]]]


class MeasurementRefused(Exception):
    def __init__(self, code: str, status: int = 409) -> None:
        super().__init__(code)
        self.code, self.status = code, status


class Stopped(Exception):
    """The person cancelled. No kind of refusal, so that no phase of the benchmark takes it for a failed one."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _code(exc: Exception) -> str:
    """A refusal by its code only: no path, no address and no text of a runtime."""
    head = str(getattr(exc, "code", exc)).split(":")[0].strip()
    return head if _CODE.fullmatch(head) else "MEASUREMENT_FAILED"


class ModelMeasurements:
    """``rows`` are the models of the last diagnostics with their next step, as the page shows them."""

    def __init__(self, settings: Settings, rows: Rows) -> None:
        self.settings, self._rows = settings, rows
        folder = Path(settings.providers_setup_path).resolve().parent
        self._record, self._own = folder / "model-measurement.json", folder / "model-measurement.run"
        self._flag = folder / "model-measurement.cancel"

    # -- what the page shows -------------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any] | None:
        for _ in range(READ_ATTEMPTS):  # Windows refuses to open a file in the moment it is replaced
            found = read_json(self._record)
            if isinstance(found, dict):
                return found if found.get("schema") == SCHEMA else None
            if not self._record.exists():
                return None
            time.sleep(0.02)
        return None

    def last(self) -> dict[str, Any] | None:
        """The last measurement that this page started, or None."""
        found = self._load()
        if found is None:
            return None
        state = INTERRUPTED if found["state"] == RUNNING and not self._working() else found["state"]
        return {**{key: value for key, value in found.items() if key not in {"schema", "folder"}}, "state": state,
                "stopping": state == RUNNING and self._flag.exists()}

    def _working(self) -> bool:
        try:
            with store_lock(self._own, timeout=0.0):
                return False
        except StoreLockTimeout:
            return True

    def _write(self, record: dict[str, Any], **change: Any) -> dict[str, Any]:
        made = {**record, **change, "updated_at": _now()}
        atomic_write_json(self._record, made)
        return made

    def unfinished(self) -> list[str]:
        """Folders without a result, newest names last. Only names: a measurement at the terminal may still write into one,
        and one that failed keeps its evidence, so a person decides about them."""
        found = self._load()
        now = found.get("folder") if found is not None and found["state"] == RUNNING and self._working() else None
        try:
            return sorted(item.name for item in measurements_dir(self.settings).iterdir()
                          if item.name != now and _FOLDER.fullmatch(item.name) and item.is_dir()
                          and not (item / REPORT_FILE).exists())[-MAX_NAMED:]
        except OSError:
            return []

    def _remove_rest(self) -> None:
        """Remove the folder of a measurement from this page whose program ended. Called with the own lock held, so no
        such measurement runs; the record names the folder it made. Every other folder stays."""
        found = self._load()
        name = found.get("folder") if found is not None and found["state"] == RUNNING else None
        if not isinstance(name, str) or not _FOLDER.fullmatch(name):
            return
        rest = measurements_dir(self.settings) / name
        if rest.is_dir() and not rest.is_symlink() and not rest.is_junction() and not (rest / REPORT_FILE).exists():
            shutil.rmtree(rest, ignore_errors=True)

    # -- measuring -----------------------------------------------------------------------------------------------------
    def _target(self, provider_id: str, model: str) -> MeasurementTarget:
        row = next((item for item in self._rows() if (item["provider_id"], item["model"]) == (provider_id, model)), None)
        if row is None:
            raise MeasurementRefused("MODEL_NOT_FOUND", 404)
        if row["next"]["step"] != MEASURE:
            raise MeasurementRefused("MODEL_NEEDS_NO_MEASUREMENT")
        item = provider_entry(self.settings, provider_id)
        return measurement_target(item, model, None)

    def start(self, provider_id: str, model: str) -> dict[str, Any]:
        """Begin in the background; answers when it has begun or was refused."""
        try:
            target = self._target(provider_id, model)
        except (ModelCommandError, SetupError, ValueError) as exc:
            raise MeasurementRefused(_code(exc)) from None
        try:
            return started_in_background(lambda began: self._run(provider_id, target, began), "pados-model-measurement")
        except MeasurementRefused:
            raise
        except Exception as exc:  # noqa: BLE001 - the caller waits for an answer
            _LOG.warning("model_measurement.not_started", error_type=type(exc).__name__)
            raise MeasurementRefused("MEASUREMENT_FAILED", 500) from None

    @contextlib.contextmanager
    def _alone(self, demand: Demand) -> Iterator[None]:
        """The GPU for this measurement alone. A lock of the book that is not free is no other measurement."""
        try:
            with reservation_book(self.settings).reserve(demand, CancelToken(), wait_seconds=WAIT_SECONDS):
                yield
        except StoreLockTimeout as exc:
            raise MeasurementRefused(exc.code) from None
        except ReservationRefused as exc:
            busy = exc.code in {QUEUE_TIMEOUT, QUEUE_FULL}
            raise MeasurementRefused("MEASUREMENT_NEEDS_A_FREE_GPU" if busy else exc.code) from None

    def _run(self, provider_id: str, target: MeasurementTarget, began: Began) -> None:
        if exclusive_session_active():  # also when the session runs this very model: it belongs to the session now
            raise MeasurementRefused(EXCLUSIVE_ACTIVE)
        demand = Demand(provider_id, target.model, "MEASUREMENT", hold_seconds=MEASURE_SECONDS, exclusive=True,
                        endpoint=target.endpoint.endpoint)
        try:
            with store_lock(self._own, timeout=1.0), self._alone(demand):
                self._flag.unlink(missing_ok=True)
                self._remove_rest()
                out = measurements_dir(self.settings) / directory_name(provider_id, target.model)
                record = self._write({"schema": SCHEMA, "provider_id": provider_id, "model": target.model, "state": RUNNING,
                                      "phase": None, "phases_done": 0, "phases": len(PHASES), "answers": 0, "code": None,
                                      "profile_id": None, "started_at": _now(), "folder": out.name})
                began(self.last() or record)
                self._finish(record, target, out)
        except StoreLockTimeout:
            raise MeasurementRefused("MEASUREMENT_ALREADY_RUNNING") from None

    def _finish(self, record: dict[str, Any], target: MeasurementTarget, out: Path) -> None:
        """Always leaves a final state; only the end of the program itself can prevent that."""
        seen: dict[str, Any] = {"phase": None, "phases_done": 0, "answers": 0}

        def tell() -> None:
            with contextlib.suppress(OSError):  # minutes of work are not lost to one progress line; the next one comes
                self._write(record, **seen)

        def log(line: str) -> None:
            name = line.removeprefix("phase ")
            if name in PHASES:
                seen.update(phase=name, phases_done=PHASES.index(name))
                tell()

        def checkpoint() -> None:
            if self._flag.exists():
                raise Stopped
            seen["answers"] += 1
            tell()

        end: dict[str, Any]
        try:
            profile, _ = measure(with_folder(target), out, log=log, checkpoint=checkpoint)
            end = {"state": DONE, "profile_id": profile.profile_id, "phase": None, "phases_done": len(PHASES)}
        except Stopped:
            shutil.rmtree(out, ignore_errors=True)  # half a measurement is of no use to anybody
            end = {"state": CANCELLED}
        except (BenchmarkRefused, EvidenceRefused) as exc:
            end = {"state": FAILED, "code": _code(exc)}
        except httpx.HTTPError:
            end = {"state": FAILED, "code": "RUNTIME_UNREACHABLE"}
        except Exception as exc:  # noqa: BLE001 - the person must see that it ended
            _LOG.warning("model_measurement.failed", error_type=type(exc).__name__)
            end = {"state": FAILED, "code": "MEASUREMENT_FAILED"}
        self._flag.unlink(missing_ok=True)
        self._write(record, **{**seen, **end})

    def cancel(self) -> dict[str, Any]:
        found = self.last()
        if found is None or found["state"] != RUNNING:
            raise MeasurementRefused("MEASUREMENT_NOT_RUNNING")
        self._flag.touch()
        return {**found, "stopping": True}

    # -- registering and revoking --------------------------------------------------------------------------------------
    def register(self, profile_id: str, confirmed_permission: str = "0") -> dict[str, Any]:
        """Record the finished measurement that the page offers. None is authorized here, but an authorization of exactly
        this model from before takes effect again. ``confirmed_permission`` names the permission the person was told about; when
        it is another one by now, also for as many projects, nothing is recorded."""
        row = next((item for item in self._rows() if item["next"].get("profile_id") == profile_id
                    and item["next"]["step"] == REGISTER), None)
        if row is None:
            raise MeasurementRefused("MEASUREMENT_NOT_FOUND", 404)
        report = next(item for item in reports(self.settings) if item["profile_id"] == profile_id)
        try:
            permission, identity = earlier_permission(self.settings, report["model_ref"])
            if identity != confirmed_permission:
                raise MeasurementRefused("EARLIER_PERMISSION_NOT_CONFIRMED")
            profile = register_report(self.settings, Path(report["path"]).expanduser(), profile_id)
        except (ModelCommandError, CatalogStoreError) as exc:
            raise MeasurementRefused(_code(exc)) from None
        except (OSError, ValueError):
            raise MeasurementRefused("MODEL_DOCUMENT_INVALID") from None
        return {"model_ref": profile.artifact.model_ref, "earlier_permission": permission, "add_to_env": _missing_settings(self.settings)}

    def revoke(self, model_ref: str) -> dict[str, Any]:
        """Take the model out of every registration. The next call is refused; a call that already runs goes on."""
        try:
            return {"model_ref": model_ref, "registrations_changed": revoke_model(self.settings, model_ref)}
        except ModelCommandError as exc:
            raise MeasurementRefused(exc.code, 404) from None
        except (OSError, ValueError):
            raise MeasurementRefused("MODEL_DOCUMENT_INVALID") from None
