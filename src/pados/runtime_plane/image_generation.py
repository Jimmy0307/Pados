# SPDX-License-Identifier: AGPL-3.0-only
"""Pictures made by a model behind the OpenAI-compatible images endpoint of a server on this computer.

Off until the owner names an ``image_model`` in the settings of such a provider and enables it; PADOS brings no model.
The server's answer is not trusted: it is read up to a limit, may not send PADOS to another address, and the picture is
checked and rebuilt like one a person attaches. A made picture is a draft by a model and never evidence of anything.
"""
from __future__ import annotations

import base64
import binascii
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from pados.compute_node.line_stream import CancelToken
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.enterprise.key_store import ProviderKeyResolver
from pados.pictures.contract import MAX_BYTES, Picture, PictureRefused, prepare
from pados.providers.setup import ProviderSettings, ProvidersSetupStore
from pados.runtime_plane.calls import CallFailed
from pados.runtime_plane.reservations import Demand, ReservationBook, ReservationRefused

PURPOSE = "MAKE_PICTURE"
Size = Literal["256x256", "512x512", "768x768", "1024x1024"]
MAX_PROMPT_CHARS = 2_000
MAX_ANSWER_BYTES = MAX_BYTES * 4 // 3 + 64 * 1024  # one picture as base64 and what stands around it
PROBE_SECONDS = 1.0
NO_PROVIDER, NOT_ENABLED, NOT_FOR_PROJECT = "NO_IMAGE_PROVIDER", "IMAGE_PROVIDER_DISABLED", "IMAGE_PROVIDER_NOT_FOR_THIS_PROJECT"
NOT_ANSWERING = "IMAGE_PROVIDER_NOT_ANSWERING"


@dataclass(frozen=True)
class Wish:
    prompt: str
    size: Size = "512x512"


def configured(settings: Settings) -> list[ProviderSettings]:
    return [item for item in ProvidersSetupStore(settings.providers_setup_path).load().providers
            if item.image_model is not None]


def usable(settings: Settings, project_id: str, level: DataClassification) -> tuple[list[ProviderSettings], str | None]:
    """The providers that may make a picture for this project, or why there is none."""
    known = configured(settings)
    enabled = [item for item in known if item.enabled]
    found = [item for item in enabled if item.admits_project(project_id) and item.max_classification.permits(level)]
    return found, None if found else NOT_FOR_PROJECT if enabled else NOT_ENABLED if known else NO_PROVIDER


def answers(item: ProviderSettings) -> bool:
    try:
        return httpx.get(f"{(item.endpoint or '').rstrip('/')}/v1/models", timeout=PROBE_SECONDS,
                         trust_env=False).status_code < 500
    except httpx.HTTPError:
        return False


def _headers(item: ProviderSettings) -> dict[str, str]:
    if item.auth_ref is None:
        return {}
    credential = ProviderKeyResolver(item.endpoint or "").resolve(item.auth_ref)
    if credential is None:
        raise CallFailed("PROVIDER_KEY_NOT_SET")
    return {"authorization": f"Bearer {credential.reveal()}"}


def _answer(item: ProviderSettings, wish: Wish) -> bytes:
    body = {"model": item.image_model, "prompt": wish.prompt, "size": wish.size, "n": 1, "response_format": "b64_json"}
    data, until = bytearray(), time.monotonic() + item.timeout_seconds
    try:
        with httpx.stream("POST", f"{(item.endpoint or '').rstrip('/')}/v1/images/generations", json=body,
                          headers=_headers(item), trust_env=False, follow_redirects=False,
                          timeout=httpx.Timeout(item.timeout_seconds, connect=5.0)) as answer:
            if answer.status_code != 200:
                raise CallFailed(f"BACKEND_HTTP_{answer.status_code}")
            for block in answer.iter_bytes():
                data += block
                if len(data) > MAX_ANSWER_BYTES:
                    raise CallFailed("PICTURE_TOO_LARGE")
                if time.monotonic() > until:  # httpx limits only the time between two pieces
                    raise CallFailed("BACKEND_TIMEOUT")
    except httpx.TimeoutException:
        raise CallFailed("BACKEND_TIMEOUT") from None
    except httpx.HTTPError:
        raise CallFailed(NOT_ANSWERING) from None
    return bytes(data)


def _decoded(raw: bytes) -> bytes:
    """Only a picture inside the answer. An address instead of it is not followed."""
    try:
        document: Any = json.loads(raw)
        return base64.b64decode(document["data"][0]["b64_json"], validate=True)
    except (ValueError, KeyError, IndexError, TypeError, RecursionError, binascii.Error):
        raise CallFailed("IMAGE_ANSWER_INVALID") from None


def make(item: ProviderSettings, wish: Wish, *, book: ReservationBook,
         before_send: Callable[[], None] = lambda: None) -> tuple[Picture, bytes]:
    """The checked picture and the bytes the server sent. Raises ``CallFailed`` with a closed code. ``before_send`` runs
    after the wait for a place and may still refuse by raising it."""
    demand = Demand(item.provider_id, str(item.image_model), PURPOSE, hold_seconds=float(item.timeout_seconds) + 10,
                    per_provider=item.limits.max_concurrent_calls, endpoint=item.endpoint)
    try:
        with book.reserve(demand, CancelToken()):
            before_send()
            data = _decoded(_answer(item, wish))
        return prepare(data), data
    except (ReservationRefused, PictureRefused) as exc:
        raise CallFailed(exc.code) from None
