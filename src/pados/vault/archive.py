# SPDX-License-Identifier: AGPL-3.0-only
"""The same notes as a ZIP: unpacked into a vault, it is the folder an export would have written."""
from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime

from pados.vault import folder, paths
from pados.vault.notes import digest
from pados.vault.snapshot import Snapshot


def _member(name: str, when: datetime) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(when.year, when.month, when.day, when.hour, when.minute, when.second))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o600 << 16
    return info


def build(snapshot: Snapshot) -> bytes:
    now = datetime.now(UTC)
    notes = folder.rendered(snapshot, {}, snapshot.folder)
    entries = {key: folder.Entry(path, digest(region), text) for key, (path, region, text) in notes.items()}
    drawn = folder.rendered_canvas(snapshot, notes)
    listing = folder.Listing(snapshot.folder, entries, now.isoformat(timespec="seconds"), (digest(drawn),))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as made:
        for path, region, _text in notes.values():
            made.writestr(_member(path, now), region)
        made.writestr(_member(folder.canvas_path(snapshot.folder), now), drawn)
        made.writestr(_member(f"{paths.ROOT}/{snapshot.folder}/{paths.MANIFEST}", now),
                      folder.listing_text(snapshot.project_id, listing))
    return buffer.getvalue()
