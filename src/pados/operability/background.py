# SPDX-License-Identifier: AGPL-3.0-only
"""Start long work on a thread of this server and answer only when it has begun, or with its refusal."""
from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

Began = Callable[[dict[str, Any]], None]


def started_in_background(work: Callable[[Began], None], name: str) -> dict[str, Any]:
    """``work`` calls ``began(record)`` once it holds its place; an exception before that is raised here. After it, the
    work itself has to keep a record of how it ended. The thread ends with the server."""
    ready = threading.Event()
    seen: dict[str, Any] = {}

    def began(record: dict[str, Any]) -> None:
        seen["record"] = record
        ready.set()

    def target() -> None:
        try:
            work(began)
        except Exception as exc:  # noqa: BLE001 - raised again for the caller, who still waits
            seen["refused"] = exc
        finally:
            ready.set()

    threading.Thread(target=target, name=name, daemon=True).start()
    ready.wait()
    if "record" in seen:
        return dict(seen["record"])
    raise seen.get("refused") or RuntimeError("BACKGROUND_WORK_ENDED_WITHOUT_BEGINNING")
