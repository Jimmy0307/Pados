# SPDX-License-Identifier: AGPL-3.0-only
"""The two ways a model arrives. Both report how far they are and stop when ``Progress`` raises.

A GGUF file grows as ``<name>.part`` and gets its name only after its size and SHA-256 were compared. What is there of
it is read again before it is continued, so a changed or shorter piece can not slip in. Ollama stores its files itself
and continues what it has; afterwards its list is compared with the manifest that was shown.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from pados.lifecycle.atomic_replace import replace_with_retry
from pados.local_intelligence.measurement import ollama_manifest_path, ollama_models_dir
from pados.model_downloads.https import Connector, DownloadRefused, connect_public, opened
from pados.model_downloads.offers import Offer

BLOCK = 1024 * 1024
OLLAMA_SILENCE_SECONDS = 900.0  # it says nothing while it checks a large file
MAX_LINE = 64 * 1024
Progress = Callable[[int], None]  # bytes that are here; raises ``Stopped`` when a person cancelled
VERIFIED, NOT_COMPARED = "VERIFIED", "NOT_COMPARED"


# --- a GGUF file ------------------------------------------------------------------------------------------------------
def file_digest(path: Path, tell: Progress = lambda done: None) -> str:
    found, done = hashlib.sha256(), 0
    with path.open("rb") as source:
        while block := source.read(BLOCK):
            found.update(block)
            done += len(block)
            tell(done)
    return found.hexdigest()


def _resume_point(part: Path, size: int, tell: Progress) -> tuple[Any, int]:
    """The digest state and length of what is there already; a piece that is too long is given up."""
    found, have = hashlib.sha256(), 0
    if not part.exists() or part.stat().st_size > size:
        part.unlink(missing_ok=True)
        return found, 0
    with part.open("rb") as source:
        while block := source.read(BLOCK):
            found.update(block)
            have += len(block)
            tell(have)
    return found, have


def _receive(offer: Offer, part: Path, have: int, digest: Any, tell: Progress, connect: Connector) -> Any:
    headers = {"Range": f"bytes={have}-"} if have else {}
    with opened(offer.source, connect=connect, headers=headers) as answer:
        if answer.status == 200 and have:  # this server always starts again
            have, digest = 0, hashlib.sha256()
        elif answer.status != (206 if have else 200) or (
                have and not answer.headers.get("content-range", "").startswith(f"bytes {have}-")):
            raise DownloadRefused("DOWNLOAD_SERVER_REFUSED", 502)
        with part.open("ab" if have else "wb") as target:
            while block := answer.read(BLOCK):
                if not have and not block.startswith(b"GGUF"):
                    raise DownloadRefused("MODEL_FILE_IS_NOT_GGUF", 422)
                have += len(block)
                if have > offer.size_bytes:
                    raise DownloadRefused("MODEL_FILE_SIZE_DIFFERS", 502)
                target.write(block)
                digest.update(block)
                tell(have)
    if have != offer.size_bytes:
        raise DownloadRefused("DOWNLOAD_INTERRUPTED", 502)
    return digest


def fetch_file(offer: Offer, folder: Path, tell: Progress, *, connect: Connector = connect_public) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    target, part = folder / offer.name, folder / f"{offer.name}.{offer.digest[:12]}.part"
    if target.exists():
        if target.stat().st_size == offer.size_bytes and file_digest(target, tell) == offer.digest:
            return VERIFIED
        raise DownloadRefused("MODEL_FILE_NAME_TAKEN")
    digest, have = _resume_point(part, offer.size_bytes, tell)
    if have < offer.size_bytes:
        digest = _receive(offer, part, have, digest, tell, connect)
    if digest.hexdigest() != offer.digest:
        part.unlink(missing_ok=True)  # nothing of it can be used
        raise DownloadRefused("MODEL_FILE_DIGEST_DIFFERS", 502)
    replace_with_retry(part, target)
    return VERIFIED


# --- Ollama -----------------------------------------------------------------------------------------------------------
def _pull_line(raw: str) -> dict[str, Any]:
    try:
        found = json.loads(raw) if len(raw) <= MAX_LINE else None
    except (ValueError, RecursionError):
        found = None
    if not isinstance(found, dict):
        raise DownloadRefused("OLLAMA_ANSWER_INVALID", 502)
    if found.get("error"):
        raise DownloadRefused("OLLAMA_COULD_NOT_DOWNLOAD", 502)
    return found


def _compared(offer: Offer, base: str) -> str:
    """Whether Ollama now has what was shown: by its digest, or by the files its own manifest names."""
    try:
        listed = httpx.get(f"{base}/api/tags", timeout=10.0, trust_env=False).json()["models"]
        served = next(str(item["digest"]) for item in listed if item["name"] == offer.name)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, StopIteration, RecursionError):
        raise DownloadRefused("OLLAMA_DOES_NOT_LIST_THE_MODEL", 502) from None
    if served.removeprefix("sha256:") == offer.digest:
        return VERIFIED
    try:
        stored = json.loads(ollama_manifest_path(ollama_models_dir(None), offer.name).read_text(encoding="utf-8"))
        files = {str(item["digest"]) for item in (*stored["layers"], stored["config"])}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return NOT_COMPARED
    if files != {digest for digest, _ in offer.parts}:
        raise DownloadRefused("MODEL_CHANGED_AT_PUBLISHER")
    return VERIFIED


def pull_ollama(offer: Offer, base: str, tell: Progress) -> str:
    done: dict[str, int] = {}
    base, finished = base.rstrip("/"), False
    try:
        with httpx.stream("POST", f"{base}/api/pull", json={"model": offer.name, "stream": True}, trust_env=False,
                          timeout=httpx.Timeout(OLLAMA_SILENCE_SECONDS, connect=5.0)) as answer:
            if answer.status_code != 200:
                raise DownloadRefused("OLLAMA_COULD_NOT_DOWNLOAD", 502)
            for raw in answer.iter_lines():
                if not raw.strip():
                    continue
                line = _pull_line(raw)
                if isinstance(line.get("digest"), str) and type(line.get("completed")) is int:
                    done = {**done, line["digest"]: line["completed"]}
                finished = finished or line.get("status") == "success"
                tell(min(offer.size_bytes, sum(done.values())))
    except httpx.HTTPError:
        raise DownloadRefused("OLLAMA_NOT_REACHABLE", 502) from None
    if not finished:
        raise DownloadRefused("DOWNLOAD_INTERRUPTED", 502)
    return _compared(offer, base)
