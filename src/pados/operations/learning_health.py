# SPDX-License-Identifier: AGPL-3.0-only
"""Health of the learning loop (component C12): are its files readable, unbroken and anchored?

The learning stores are a library whose files the owner places, so PADOS knows them only when ``PADOS_LEARNING_CONFIG``
names them. The file is JSON, ``{"schema_version": "pados.learning.paths.v1", "outcome_store": ..., "advice_log": ...,
"advice_anchor": ..., "loop_store": ...}``, with absolute paths and any part left out.

The checks only read. They take no lock, create nothing and never complete an interrupted anchor. An ``OK`` says that
the files are intact, not that any advice is right.
"""
from __future__ import annotations

import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from pados.capability_loop.store import LoopStore, LoopStoreError
from pados.learning.advice_log import ADVICE_LOG_MAX_BYTES, AdviceLogEntry, chain_report
from pados.learning.anchor import AnchorError, FileAnchor
from pados.learning.records import OutcomeRecord
from pados.learning.store import DEFAULT_MAX_BYTES, JsonlFile, LearningStoreError
from pados.operability.health import CheckStatus, DependencyCheck

_NEARLY_FULL = 0.9
_MAX_CONFIG_BYTES = 16 * 1024
CHECKS = ("learning_outcome_store", "learning_advice_log", "capability_loop_store")
_Stamp = tuple[tuple[int, int, int] | None, ...]


class LearningPaths(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["pados.learning.paths.v1"]
    outcome_store: Path | None = None
    advice_log: Path | None = None
    advice_anchor: Path | None = None
    loop_store: Path | None = None

    @field_validator("outcome_store", "advice_log", "advice_anchor", "loop_store")
    @classmethod
    def _absolute(cls, value: Path | None) -> Path | None:
        if value is not None and not value.is_absolute():
            raise ValueError("LEARNING_PATH_NOT_ABSOLUTE")
        return value


def load_paths(path: str | Path) -> LearningPaths:
    with Path(path).open("rb") as handle:
        return LearningPaths.model_validate_json(handle.read(_MAX_CONFIG_BYTES + 1)[:_MAX_CONFIG_BYTES])


def _outcomes(path: Path) -> str | None:
    file = JsonlFile(path)
    lines = file.read_lines()
    try:
        for line in lines:
            OutcomeRecord.from_record(line)
    except ValueError:
        return "LEARNING_STORE_CORRUPT"
    size = path.stat().st_size
    return "LEARNING_STORE_NEARLY_FULL" if size > DEFAULT_MAX_BYTES * _NEARLY_FULL else None


def _advice(path: Path, anchor: Path | None) -> str | None:
    lines = JsonlFile(path, max_bytes=ADVICE_LOG_MAX_BYTES).read_lines()
    try:
        entries = [AdviceLogEntry.model_validate(line) for line in lines]
    except ValueError:
        return "LEARNING_STORE_CORRUPT"
    if anchor is None:
        report = chain_report(entries, now=datetime.now(UTC))
        return report.code if not report.ok else "ADVICE_LOG_NOT_ANCHORED" if entries else None
    latest, markers = FileAnchor(anchor).peek()
    if latest is None:
        return "ADVICE_LOG_NOT_ANCHORED" if entries else None
    report = chain_report(entries, now=datetime.now(UTC), checkpoint=latest, anchored_markers=markers)
    if not report.ok:
        return report.code
    head = entries[-1]
    return None if (head.seq, head.entry_hash) == (latest.seq, latest.entry_hash) else "ADVICE_LOG_HEAD_NOT_ANCHORED"


def _loop(path: Path) -> str | None:
    LoopStore(path).check()
    return None


def _stamp(*paths: Path | None) -> _Stamp:
    found: list[tuple[int, int, int] | None] = []
    for path in paths:
        try:
            info = os.stat(path) if path is not None else None
        except FileNotFoundError:
            info = None
        found.append(None if info is None else (info.st_ino, info.st_size, info.st_mtime_ns))
    return tuple(found)


_results: dict[str, tuple[tuple[Path | None, ...], _Stamp, str | None]] = {}
_results_lock = threading.Lock()


def _checked(name: str, path: Path | None, verify: Callable[[Path], str | None], *extra: Path | None) -> DependencyCheck:
    def result(status: CheckStatus, reason: str | None = None) -> DependencyCheck:
        return DependencyCheck(name=name, required=False, status=status, reason=reason)

    if path is None:
        return result(CheckStatus.NOT_CONFIGURED, "LEARNING_LOOP_NOT_CONFIGURED")
    try:
        if not path.parent.is_dir():
            return result(CheckStatus.DEGRADED, "LEARNING_STORE_UNREACHABLE")
        stamp, places = _stamp(path, *extra), (path, *extra)
        if stamp[0] is None and all(item is None for item in stamp[1:]):
            return result(CheckStatus.OK)  # nothing was learned yet: the first append creates the file
        with _results_lock:
            known = _results.get(name)
        # A file that did not change is not parsed again: readiness is asked for every few seconds.
        problem = known[2] if known is not None and known[:2] == (places, stamp) else verify(path)
        with _results_lock:
            _results[name] = (places, stamp, problem)
    except (LearningStoreError, LoopStoreError, AnchorError) as error:
        problem = error.code
    except OSError:
        problem = "LEARNING_STORE_UNREADABLE"
    return result(CheckStatus.OK) if problem is None else result(CheckStatus.DEGRADED, problem)


def learning_checks(config: str) -> tuple[DependencyCheck, ...]:
    """One optional check per store, always in the order of ``CHECKS``."""
    if not config.strip():
        return tuple(DependencyCheck(name=name, required=False, status=CheckStatus.NOT_CONFIGURED,
                                     reason="LEARNING_LOOP_NOT_CONFIGURED") for name in CHECKS)
    try:
        paths = load_paths(config.strip())
    except (OSError, ValidationError):
        return tuple(DependencyCheck(name=name, required=False, status=CheckStatus.DEGRADED,
                                     reason="LEARNING_CONFIG_INVALID") for name in CHECKS)
    anchor_head = None if paths.advice_anchor is None else paths.advice_anchor / FileAnchor.HEAD
    return (_checked(CHECKS[0], paths.outcome_store, _outcomes),
            _checked(CHECKS[1], paths.advice_log, lambda path: _advice(path, paths.advice_anchor), anchor_head),
            _checked(CHECKS[2], paths.loop_store, _loop))
