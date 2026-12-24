# SPDX-License-Identifier: AGPL-3.0-only
"""The notes of one project in the vault folder.

What PADOS may replace is decided by its own list (``.pados-export.json`` in the project's folder): a file is replaced
only when the list has it and its PADOS part is still, byte for byte, what PADOS wrote. So a file from someone else and a
note a person edited stay as they are and are named in the report. Text below the END line is always kept.

The list is written before the notes, with the old and the new hash of each, so that an export that was stopped half way
is recognised as PADOS's own work by the next one.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.control.product_errors import ProductControlError
from pados.vault import canvas, paths
from pados.vault.notes import FORMAT, NOTE_MAX_BYTES, ParsedNote, digest, parse, render
from pados.vault.snapshot import Snapshot

_SHA = re.compile(r"[0-9a-f]{64}")
_KEY = re.compile(r"[a-z]{1,20}:[0-9a-f-]{8,64}")
_MANIFEST_MAX = 8 * 1024 * 1024
_FOLDERS_MAX = 1000


@dataclass(frozen=True)
class Entry:
    path: str
    region: str  # hash of the PADOS part as PADOS wrote it
    text: str  # Record.text_hash at that time
    before: str = ""  # the hash an unfinished export was replacing


@dataclass(frozen=True)
class Listing:
    """PADOS's list of the notes it wrote for one project."""

    folder: str
    entries: Mapping[str, Entry] = field(default_factory=dict)
    exported_at: str = ""
    canvas: tuple[str, ...] = ()  # the hash of the map as PADOS wrote it; two while an export is unfinished


@dataclass(frozen=True)
class Skipped:
    path: str
    reason: str  # NOT_WRITTEN_BY_PADOS, EDITED, UNREADABLE


@dataclass(frozen=True)
class ExportReport:
    folder: str
    written: int
    unchanged: int
    removed: int
    skipped: tuple[Skipped, ...]
    left_out: Mapping[str, int]
    map: str = "UNCHANGED"  # or WRITTEN, or LEFT_ALONE: then ``skipped`` has the reason


def _entry(value: object, folder: str) -> Entry:
    """The list lies in the vault, so it is checked like any input: no path outside the project's own folder."""
    if not isinstance(value, dict) or not all(isinstance(value.get(key), str) for key in ("path", "region", "text")):
        raise ValueError("ENTRY")
    entry = Entry(value["path"], value["region"], value["text"], str(value.get("before") or ""))
    if not entry.path.startswith(f"{paths.ROOT}/{folder}/") or not entry.path.endswith(".md") or ".." in entry.path.split("/"):
        raise ValueError("ENTRY_PATH")
    if not all(_SHA.fullmatch(item) for item in (entry.region, entry.text, entry.before or entry.region)):
        raise ValueError("ENTRY_HASH")
    return entry


def _load_listing(file: Path, folder: str) -> tuple[str, Listing] | None:
    if paths.is_link(file.parent) or paths.is_link(file) or not file.is_file():
        return None
    try:
        if file.stat().st_size > _MANIFEST_MAX:
            raise ValueError("SIZE")
        data = json.loads(file.read_text(encoding="utf-8"))
        entries = {key: _entry(value, folder) for key, value in data["entries"].items() if _KEY.fullmatch(key)}
        maps = tuple(item for item in data.get("canvas") or () if isinstance(item, str) and _SHA.fullmatch(item))
        return str(data["project_id"]), Listing(folder, entries, str(data.get("exported_at") or "")[:40], maps[:2])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ProductControlError("VAULT_LIST_DAMAGED", 409) from exc


def read_listing(root: Path, project_id: str, folder: str) -> Listing:
    """The list of this project, found by its id: the folder keeps its name when the project is renamed."""
    base = root / paths.ROOT
    if paths.is_link(base):
        raise ProductControlError("VAULT_LINK_REFUSED", 409)
    if not base.is_dir():
        return Listing(folder)
    suffix = f" {project_id[:8]}"
    for found in sorted(item.name for item in base.iterdir() if item.name.endswith(suffix))[:_FOLDERS_MAX]:
        loaded = _load_listing(base / found / paths.MANIFEST, found)
        if loaded is not None and loaded[0] == project_id:
            return loaded[1]
    return Listing(folder)


def listing_text(project_id: str, listing: Listing) -> str:
    entries = {key: {"path": item.path, "region": item.region, "text": item.text,
                     **({"before": item.before} if item.before else {})} for key, item in sorted(listing.entries.items())}
    return json.dumps({"format": FORMAT, "project_id": project_id, "exported_at": listing.exported_at,
                       "canvas": list(listing.canvas), "entries": entries}, ensure_ascii=False, indent=1) + "\n"


def read_note(path: Path) -> str | None:
    """A note's text; ``None`` when it is not a plain UTF-8 file of a sensible size."""
    try:
        if paths.is_link(path) or not path.is_file() or path.stat().st_size > NOTE_MAX_BYTES * 2:
            return None
        return path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None


def canvas_path(folder: str) -> str:
    return f"{paths.ROOT}/{folder}/{canvas.NAME}"


def rendered_canvas(snapshot: Snapshot, notes: Mapping[str, tuple[str, str, str]]) -> str:
    return canvas.render(snapshot.records, {key: path for key, (path, _region, _text) in notes.items()})


def _canvas_hash(target: Path) -> str | None:
    """Of the map as it lies in the vault; an empty text for something that is not a file of a sensible size."""
    if not os.path.lexists(target):
        return None
    try:
        usable = not paths.is_link(target) and target.is_file() and target.stat().st_size <= canvas.MAX_BYTES
        return hashlib.sha256(target.read_bytes()).hexdigest() if usable else ""
    except OSError:
        return ""


@dataclass(frozen=True)
class _Canvas:
    """What happens to the map: written, left as it is, or left alone because it is not PADOS's any more."""

    path: str
    content: str
    seen: str | None
    known: tuple[str, ...]

    @property
    def new(self) -> str:
        return digest(self.content)

    @property
    def skipped(self) -> tuple[Skipped, ...]:
        if self.seen is None or self.seen in (*self.known, self.new):
            return ()
        return (Skipped(self.path, "EDITED" if self.known else "NOT_WRITTEN_BY_PADOS"),)

    @property
    def during(self) -> tuple[str, ...]:
        return self.known if self.skipped else tuple(dict.fromkeys((self.new, *((self.seen,) if self.seen else ()))))

    def apply(self, root: Path) -> tuple[bool, tuple[Skipped, ...]]:
        """(written, left alone)"""
        if self.skipped or self.seen == self.new:
            return False, self.skipped
        if _canvas_hash(paths.inside(root, self.path)) != self.seen:  # saved in Obsidian since it was read
            return False, (Skipped(self.path, "EDITED"),)
        _write(root, self.path, self.content)
        return True, ()


def _write(root: Path, relative: str, content: str) -> None:
    """Whole or not at all; the way to the file is checked again right before it is written."""
    target = paths.inside(root, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    target = paths.inside(root, relative)
    temporary = target.with_name(f".{secrets.token_hex(8)}.pados-tmp")
    try:
        with open(temporary, "xb") as stream:
            stream.write(content.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _exclusive(root: Path, folder: str) -> Iterator[None]:
    target = paths.inside(root, f"{paths.ROOT}/{folder}")
    target.mkdir(parents=True, exist_ok=True)
    paths.inside(root, f"{paths.ROOT}/{folder}/{paths.MANIFEST}.lock")
    try:
        with store_lock(target / paths.MANIFEST):
            yield
    except StoreLockTimeout as exc:
        raise ProductControlError("VAULT_EXPORT_RUNNING", 409) from exc


@dataclass(frozen=True)
class _Write:
    key: str
    path: str
    content: str
    seen: str | None  # the file as it was read when this was planned


@dataclass(frozen=True)
class _Plan:
    writes: tuple[_Write, ...]
    removals: tuple[_Write, ...]  # ``content`` is empty
    during: dict[str, Entry]
    after: dict[str, Entry]
    skipped: tuple[Skipped, ...]
    unchanged: int


def rendered(snapshot: Snapshot, known: Mapping[str, str], folder: str) -> dict[str, tuple[str, str, str]]:
    """key -> (path, PADOS part, text hash) for every note of the project."""
    chosen = paths.assign_paths(snapshot.records, folder, known)
    return {record.key: (chosen[record.key], render(record, snapshot.project_id, chosen, snapshot.titles), record.text_hash)
            for record in snapshot.records}


def _own(parsed: ParsedNote | None, entry: Entry | None, new: str, taken: str | None) -> bool:
    """Is the PADOS part of this file still PADOS's to replace? ``taken`` is an edit already imported as a proposal."""
    if parsed is None or entry is None:
        return False
    return parsed.region_hash in {entry.region, new, entry.before or entry.region, taken or entry.region}


def _plan(root: Path, listing: Listing, notes: Mapping[str, tuple[str, str, str]], taken: Mapping[str, str]) -> _Plan:
    writes: list[_Write] = []
    during, after = dict(listing.entries), dict(listing.entries)
    skipped, unchanged = [], 0
    for key, (path, region, text) in notes.items():
        target, entry, new = paths.inside(root, path), listing.entries.get(key), digest(region)
        parsed = content = None
        if os.path.lexists(target):
            content = read_note(target)
            parsed = parse(content) if content is not None else None
            if not _own(parsed, entry, new, taken.get(key)):
                reason = "NOT_WRITTEN_BY_PADOS" if entry is None else "EDITED" if parsed else "UNREADABLE"
                skipped.append(Skipped(path, reason))
                continue
        after[key] = Entry(path, new, text)
        if parsed is not None and parsed.region_hash == new:
            unchanged += 1
            continue
        during[key] = Entry(path, new, text, before=parsed.region_hash if parsed else "")
        writes.append(_Write(key, path, region + (parsed.own_text if parsed else ""), content))
    removals = []
    for key, entry in listing.entries.items():
        if key in notes:
            continue
        target = paths.inside(root, entry.path)
        if not os.path.lexists(target):
            after.pop(key)
            continue
        content = read_note(target)
        parsed = parse(content) if content is not None else None
        if parsed is not None and _own(parsed, entry, entry.region, None) and not parsed.own_text.strip():
            removals.append(_Write(key, entry.path, "", content))
            after.pop(key)
        else:
            skipped.append(Skipped(entry.path, "EDITED"))
    return _Plan(tuple(writes), tuple(removals), during, after, tuple(skipped), unchanged)


def _as_seen(target: Path, seen: str | None) -> bool:
    return not os.path.lexists(target) if seen is None else read_note(target) == seen


def _apply(root: Path, plan: _Plan, listing: Listing) -> tuple[dict[str, Entry], tuple[Skipped, ...]]:
    """Write and remove as planned. A note that a person saved since it was read is left alone, like any edited note."""
    after, late = dict(plan.after), []
    for item in (*plan.writes, *plan.removals):
        target = paths.inside(root, item.path)
        if not _as_seen(target, item.seen):
            late.append(Skipped(item.path, "EDITED"))
            after.pop(item.key, None)
            after |= {item.key: listing.entries[item.key]} if item.key in listing.entries else {}
            continue
        if item.content:
            _write(root, item.path, item.content)
        else:
            target.unlink()
    return after, tuple(late)


def _count(planned: tuple[_Write, ...], late: tuple[Skipped, ...]) -> int:
    paths_left = {item.path for item in late}
    return sum(1 for item in planned if item.path in paths_left)


def export(root: Path, snapshot: Snapshot, *, taken: Mapping[str, str] | None = None) -> ExportReport:
    """Bring the project's notes up to date. ``taken``: per note, the hash of an edit that already became a proposal."""
    folder = read_listing(root, snapshot.project_id, snapshot.folder).folder
    with _exclusive(root, folder):
        listing = read_listing(root, snapshot.project_id, snapshot.folder)
        notes = rendered(snapshot, {key: item.path for key, item in listing.entries.items()}, folder)
        plan = _plan(root, listing, notes, taken or {})
        place = canvas_path(folder)
        drawn = _Canvas(place, rendered_canvas(snapshot, notes), _canvas_hash(paths.inside(root, place)), listing.canvas)
        manifest = f"{paths.ROOT}/{folder}/{paths.MANIFEST}"
        now = datetime.now(UTC).isoformat(timespec="seconds")
        _write(root, manifest, listing_text(snapshot.project_id, replace(listing, folder=folder, entries=plan.during, canvas=drawn.during)))
        after, late = _apply(root, plan, listing)
        mapped, left_alone = drawn.apply(root)
        ours = listing.canvas if left_alone else (drawn.new,)
        _write(root, manifest, listing_text(snapshot.project_id, Listing(folder, after, now, ours)))
        paths.inside(root, f"{paths.ROOT}/{folder}/{paths.INBOX}").mkdir(exist_ok=True)
    return ExportReport(folder=f"{paths.ROOT}/{folder}", written=len(plan.writes) - _count(plan.writes, late),
                        unchanged=plan.unchanged,
                        removed=len(plan.removals) - _count(plan.removals, late),
                        skipped=plan.skipped + late + left_alone, left_out=snapshot.left_out,
                        map="WRITTEN" if mapped else "LEFT_ALONE" if left_alone else "UNCHANGED")


def as_json(report: ExportReport) -> dict[str, Any]:
    return {"folder": report.folder, "written": report.written, "unchanged": report.unchanged, "removed": report.removed,
            "skipped": [{"path": item.path, "reason": item.reason} for item in report.skipped],
            "left_out": dict(report.left_out), "map": report.map}
