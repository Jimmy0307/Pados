# SPDX-License-Identifier: AGPL-3.0-only
"""What works with pictures and model downloads on this installation, and why the rest does not."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from pados.config import Settings
from pados.model_downloads.service import ModelDownloads
from pados.providers.setup import GATEWAY_KIND, ProviderSettings
from pados.runtime_plane import image_generation
from pados.runtime_plane.plan import Candidate
from pados.runtime_plane.vision import SIGHT_UNKNOWN, UNKNOWN, Sight, VisionBook

WORKS, NOT_HERE = "WORKS", "NOT_HERE"
READY = "AUTHORIZED_AND_MEASURED"
Row = dict[str, Any]


def with_sight(rows: list[Row], views: list[Row], entries: Iterable[ProviderSettings], book: VisionBook) -> list[Row]:
    """Each model with what is known about it and pictures. A runtime that did not answer last time is not asked."""
    by_id = {item.provider_id: item for item in entries}
    up = {view["provider_id"] for view in views if view["reachability"]["state"] == "REACHABLE"}

    def sight(row: Row) -> Sight:
        item = by_id.get(row["provider_id"])
        return book.of(item, row["model"], row.get("model_ref") or "") if item is not None and row["provider_id"] in up \
            else Sight(None, UNKNOWN)

    return [{**row, "pictures": sight(row).view()} for row in rows]


def _feature(code: str | None, names: Iterable[str] = ()) -> Row:
    return {"state": WORKS if code is None else NOT_HERE, "code": code, "with": sorted(set(names))}


def _reading(rows: list[Row], also: list[str]) -> Row:
    seeing = [row for row in rows if row["pictures"]["supported"]]
    ready = [row["model"] for row in seeing if row["governance"] == READY]
    if ready or also:
        return _feature(None, [*ready, *also])
    if seeing:
        return _feature("SEEING_MODEL_NOT_AUTHORIZED", [row["model"] for row in seeing])
    unknown = any(row["pictures"]["code"] == SIGHT_UNKNOWN and row["governance"] == READY for row in rows)
    return _feature("MODEL_SIGHT_UNKNOWN" if unknown else "NO_LOCAL_MODEL_SEES_PICTURES" if rows else "NO_MODEL_FOUND")


def _downloads(settings: Settings, views: list[Row]) -> tuple[Row, Row]:
    ollama = next((view for view in views if view["kind"] == "ollama"), None)
    code = None if ollama is not None and ollama["reachability"]["state"] == "REACHABLE" else "OLLAMA_NOT_REACHABLE"
    return _feature(code), {**_feature(None), "folder": ModelDownloads(settings).shown_folder()}


def _making(settings: Settings, answers: Callable[[ProviderSettings], bool]) -> Row:
    known = image_generation.configured(settings)
    enabled = [item for item in known if item.enabled]
    up = [item for item in enabled if answers(item)]
    code = None if up else image_generation.NOT_ANSWERING if enabled else image_generation.NOT_ENABLED if known \
        else image_generation.NO_PROVIDER
    return _feature(code, [item.display_name or item.provider_id for item in up or enabled or known])


def features(settings: Settings, rows: list[Row], views: list[Row], candidates: Iterable[Candidate], book: VisionBook, *,
             answers: Callable[[ProviderSettings], bool] = image_generation.answers) -> Row:
    """``rows`` come from ``with_sight``. A cloud model can answer in the chat, but never drafts a step."""
    cloud = [item.model for item in candidates if item.provider.kind == GATEWAY_KIND and item.provider.enabled
             and book.of(item.provider, item.model, item.model_ref).supported]
    ollama, files = _downloads(settings, views)
    return {"CHAT_PICTURES": _reading(rows, cloud), "PICTURE_DRAFTS": _reading(rows, []), "OLLAMA_DOWNLOADS": ollama,
            "FILE_DOWNLOADS": files, "MAKE_PICTURES": _making(settings, answers)}
