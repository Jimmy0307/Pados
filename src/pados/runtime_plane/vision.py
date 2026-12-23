# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a model can look at pictures: what its runtime says, or a check with a picture that it passed.

A name proves nothing here. Ollama lists the abilities of each model and a llama.cpp server says whether a projector
file is loaded; that answer is taken in both directions. Where the runtime does not say, the ability is unknown and no
picture is offered until the model named the digits in a picture made for the check. Such a result belongs to exactly
this provider, model reference and address. A gateway's reference names its contract, so an edited contract needs a new
check. Whether a model may be used at all is not decided here, and how good it is with pictures is not measured.
"""
from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pados.compute_node.backends import (
    LLAMA_CPP_NATIVE,
    BackendError,
    LlamaCppServerBackend,
    Transport,
    http_transport,
)
from pados.compute_node.line_stream import CancelToken
from pados.config import Settings
from pados.connectivity.storage import atomic_write_json, read_json, store_lock
from pados.pictures import probe
from pados.providers.setup import GATEWAY_KIND, ProviderSettings
from pados.runtime_plane.calls import CallFailed, run_call
from pados.runtime_plane.plan import CallPlan
from pados.runtime_plane.reservations import ReservationBook
from pados.runtime_plane.spending_guard import SpendingGuard

SCHEMA = "pados.picture-checks.v1"
RUNTIME, CHECK, UNKNOWN = "RUNTIME", "CHECK", "UNKNOWN"
CANNOT_SEE, SIGHT_UNKNOWN = "MODEL_CANNOT_SEE_PICTURES", "MODEL_SIGHT_UNKNOWN"
PURPOSE = "PICTURE_CHECK"
KEEP_SECONDS, ASK_SECONDS, MAX_CHECKS = 15.0, 2.0, 200


@dataclass(frozen=True)
class Sight:
    """``supported`` is None when nobody knows; only True lets a picture through."""

    supported: bool | None
    basis: str
    checked_at: str | None = None

    @property
    def refusal(self) -> str | None:
        return None if self.supported else SIGHT_UNKNOWN if self.supported is None else CANNOT_SEE

    def view(self) -> dict[str, Any]:
        return {"supported": self.supported, "basis": self.basis, "checked_at": self.checked_at, "code": self.refusal}


_SEEN: dict[tuple[str, str, str], tuple[float, bool | None]] = {}
_SEEN_LOCK = threading.Lock()


def forget_reported() -> None:
    with _SEEN_LOCK:
        _SEEN.clear()


class VisionBook:
    def __init__(self, settings: Settings, *, transport: Transport | None = None) -> None:
        self.path = Path(settings.providers_setup_path).resolve().parent / "picture-checks.json"
        self._call = transport or http_transport()

    def _ask_runtime(self, item: ProviderSettings, model: str) -> bool | None:
        endpoint = (item.endpoint or "").rstrip("/")
        try:
            if item.kind == "ollama":
                status, body = self._call("POST", f"{endpoint}/api/show", {"model": model}, ASK_SECONDS)
                abilities = body.get("capabilities") if status == 200 and isinstance(body, dict) else None
                return "vision" in abilities if isinstance(abilities, list) else None
            if item.kind == LLAMA_CPP_NATIVE:
                return LlamaCppServerBackend("pados-vision", endpoint, transport=self._call,
                                             probe_timeout=ASK_SECONDS).state().vision
        except BackendError:
            return None
        return None

    def _reported(self, item: ProviderSettings, model: str) -> bool | None:
        if item.endpoint is None or item.kind == GATEWAY_KIND:
            return None
        key, now = (item.kind, item.endpoint, model), time.monotonic()
        with _SEEN_LOCK:
            known = _SEEN.get(key)
        if known is not None and now - known[0] < KEEP_SECONDS:
            return known[1]
        found = self._ask_runtime(item, model)
        with _SEEN_LOCK:
            fresh = {k: v for k, v in _SEEN.items() if now - v[0] < KEEP_SECONDS}
            _SEEN.clear()
            _SEEN.update({**fresh, key: (now, found)})
        return found

    @staticmethod
    def _key(item: ProviderSettings, model_ref: str) -> str:
        return hashlib.sha256("\n".join((item.provider_id, item.kind, item.endpoint or "", model_ref)).encode()).hexdigest()

    def _checks(self) -> dict[str, Any]:
        document = read_json(self.path)
        checks = document.get("checks") if isinstance(document, dict) and document.get("schema") == SCHEMA else None
        return checks if isinstance(checks, dict) else {}

    def of(self, item: ProviderSettings, model: str, model_ref: str) -> Sight:
        reported = self._reported(item, model)
        if reported is not None:
            return Sight(reported, RUNTIME)
        found = self._checks().get(self._key(item, model_ref))
        if not isinstance(found, dict) or not isinstance(found.get("passed"), bool):
            return Sight(None, UNKNOWN)
        return Sight(found["passed"], CHECK, str(found.get("at")))

    def of_plan(self, plan: CallPlan) -> Sight:
        return self.of(plan.provider, plan.model, plan.model_ref)

    def check(self, plan: CallPlan, *, book: ReservationBook, spending: SpendingGuard | None) -> Sight:
        """Ask the model for the digits of a new picture and keep the answer's result, never its text. Raises
        ``CallFailed`` when the model could not be asked; then nothing is known and nothing is kept."""
        digits, answer = probe.new_digits(), []  # type: ignore[var-annotated]
        try:
            run_call(plan, [{"role": "user", "content": probe.QUESTION}], pictures=(probe.draw(digits),), book=book,
                     cancel=CancelToken(), purpose=PURPOSE, call_id=str(uuid4()), on_start=lambda: None,
                     on_text=answer.append, spending=spending)
        except CallFailed as exc:
            if not exc.code.startswith("BACKEND_HTTP_4") and exc.code != "EMPTY_COMPLETION":
                raise
            answer = []  # the server refused a request with a picture, or had nothing to say about it
        return self._keep(plan, probe.passed("".join(answer), digits))

    def _keep(self, plan: CallPlan, passed: bool) -> Sight:
        now = datetime.now(UTC).isoformat()
        with store_lock(self.path):
            entry = {"passed": passed, "at": now, "provider_id": plan.provider.provider_id, "model_ref": plan.model_ref}
            checks = {**self._checks(), self._key(plan.provider, plan.model_ref): entry}
            newest = sorted(checks.items(), key=lambda pair: str(pair[1].get("at")))[-MAX_CHECKS:]
            atomic_write_json(self.path, {"schema": SCHEMA, "checks": dict(newest)})
        return Sight(passed, CHECK, now)
