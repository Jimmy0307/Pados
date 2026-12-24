# SPDX-License-Identifier: AGPL-3.0-only
"""What a download would bring, read from the publisher before anything is downloaded.

``ollama_offer``  the manifest of a model in Ollama's public registry: every file with its size, and the licence text.
``gguf_offer``    one GGUF file at an https address. The person gives its SHA-256, or the publisher's API states it
                  (Hugging Face); the address is then pinned to the commit it names now.

``Offer.offer_id`` is made of everything that decides what arrives. Starting needs exactly this id, so what a person
agreed to is what is downloaded, or nothing.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from pados.model_downloads.https import (
    Connector,
    DownloadRefused,
    connect_public,
    opened,
    parse_json,
    read_small,
    split_https,
)

OLLAMA, GGUF = "OLLAMA", "GGUF_FILE"
REGISTRY = "https://registry.ollama.ai/v2"
HUGGING_FACE = "huggingface.co"
MAX_MANIFEST, MAX_LICENCE, MAX_API = 1024 * 1024, 64 * 1024, 2 * 1024 * 1024
MAX_MODEL_BYTES = 2 * 1024**4
_PART = r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
_NAME = re.compile(rf"(?:(?P<owner>{_PART})/)?(?P<model>{_PART})(?::(?P<tag>{_PART}))?")
_SHA = re.compile(r"[0-9a-f]{64}")
_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,149}\.gguf")
_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com\d|lpt\d)\..*")  # names Windows does not treat as files
_REPOSITORY = re.compile(rf"/(?P<repo>{_PART}/{_PART})/(?:resolve|blob)/(?P<revision>[^/]+)/(?P<path>.+)")
PERSON, PUBLISHER, REGISTRY_BASIS = "GIVEN_BY_THE_PERSON", "STATED_BY_THE_PUBLISHER", "REGISTRY_MANIFEST"


@dataclass(frozen=True)
class Offer:
    kind: str
    name: str  # the Ollama name with its tag, or the file name
    source: str  # where it comes from, without a query
    digest: str  # SHA-256 of the manifest or of the file
    digest_basis: str
    size_bytes: int
    parts: tuple[tuple[str, int], ...] = ()  # Ollama: digest and size of every file
    licence: str | None = None  # as the publisher states it; None when nobody states one
    licence_text: str | None = None
    has_projector: bool | None = None  # Ollama: a file for looking at pictures is part of it

    @property
    def offer_id(self) -> str:
        fixed = [self.kind, self.name, self.source, self.digest, self.size_bytes, self.licence]
        return hashlib.sha256(json.dumps(fixed).encode()).hexdigest()

    def view(self) -> dict[str, Any]:
        return {**{key: value for key, value in asdict(self).items() if key != "parts"}, "offer_id": self.offer_id,
                "files": max(1, len(self.parts))}


# --- Ollama -----------------------------------------------------------------------------------------------------------
def ollama_name(raw: str) -> tuple[str, str, str]:
    """Owner, model and tag. Only Ollama's own registry: another host would need its own rules for size and licence."""
    match = _NAME.fullmatch(raw.strip())
    if match is None:
        raise DownloadRefused("MODEL_NAME_INVALID", 422)
    return match["owner"] or "library", match["model"], match["tag"] or "latest"


def _layers(manifest: Any) -> list[dict[str, Any]]:
    layers = manifest.get("layers") if isinstance(manifest, dict) else None
    config = manifest.get("config") if isinstance(manifest, dict) else None
    found = [*(layers if isinstance(layers, list) else []), *([config] if isinstance(config, dict) else [])]
    for item in found:
        if not isinstance(item, dict) or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(item.get("digest"))) \
                or type(item.get("size")) is not int or not 0 <= item["size"] <= MAX_MODEL_BYTES:
            raise DownloadRefused("PUBLISHER_ANSWER_INVALID", 502)
    return found


def _of_type(layers: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [item for item in layers if str(item.get("mediaType", "")).endswith(f".{kind}")]


def _readable(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    return "".join(char for char in text if char == "\n" or char.isprintable()).strip()


def _ollama_licence(base: str, layers: list[dict[str, Any]], connect: Connector) -> tuple[str | None, str | None]:
    texts = []
    for item in _of_type(layers, "license")[:4]:
        if item["size"] > MAX_LICENCE:
            raise DownloadRefused("PUBLISHER_ANSWER_INVALID", 502)
        data = read_small(f"{base}/blobs/{item['digest']}", MAX_LICENCE, connect=connect)
        if f"sha256:{hashlib.sha256(data).hexdigest()}" != item["digest"]:
            raise DownloadRefused("PUBLISHER_ANSWER_INVALID", 502)
        texts.append(_readable(data))
    first = [next((line.strip() for line in text.splitlines() if line.strip()), "") for text in texts]
    return (" / ".join(line[:100] for line in first if line) or None), ("\n\n".join(texts) or None)


def ollama_offer(raw: str, *, connect: Connector = connect_public) -> Offer:
    owner, model, tag = ollama_name(raw)
    base = f"{REGISTRY}/{owner}/{model}"
    data = read_small(f"{base}/manifests/{tag}", MAX_MANIFEST, connect=connect,
                      headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
    layers = _layers(parse_json(data))
    if not _of_type(layers, "model"):
        raise DownloadRefused("MODEL_HAS_NO_FILES", 422)  # a name for a model that runs at the publisher
    licence, text = _ollama_licence(base, layers, connect)
    parts = tuple({item["digest"]: int(item["size"]) for item in layers}.items())
    return Offer(OLLAMA, f"{model}:{tag}" if owner == "library" else f"{owner}/{model}:{tag}",
                 f"registry.ollama.ai/{owner}/{model}", hashlib.sha256(data).hexdigest(), REGISTRY_BASIS,
                 sum(size for _, size in parts), parts, licence, text, bool(_of_type(layers, "projector")))


# --- a GGUF file ------------------------------------------------------------------------------------------------------
def _file_name(target: str) -> str:
    name = unquote(target.split("?", 1)[0]).rsplit("/", 1)[-1]
    if not _FILE.fullmatch(name) or _RESERVED.fullmatch(name) or ".." in name:
        raise DownloadRefused("MODEL_FILE_NAME_INVALID", 422)
    return name


def _hugging_face(target: str, given: str | None, connect: Connector) -> Offer | None:
    """The file as its publisher describes it, at the commit the address means now. None for another kind of page."""
    match = _REPOSITORY.fullmatch(unquote(target.split("?", 1)[0]))
    if match is None:
        return None
    api, path = f"https://{HUGGING_FACE}/api/models/{match['repo']}", match["path"]
    about = parse_json(read_small(f"{api}/revision/{quote(match['revision'], safe='')}", MAX_API, connect=connect))
    commit = about.get("sha") if isinstance(about, dict) else None
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise DownloadRefused("PUBLISHER_ANSWER_INVALID", 502)
    listed = parse_json(read_small(f"{api}/paths-info/{commit}", MAX_API, connect=connect,
                                   headers={"Content-Type": "application/json"}, body=json.dumps({"paths": [path]}).encode()))
    entry = next((item for item in listed if isinstance(item, dict) and item.get("path") == path), None) \
        if isinstance(listed, list) else None
    lfs = entry.get("lfs") if entry else None
    stated = lfs.get("oid") if isinstance(lfs, dict) else None
    size = lfs.get("size") if isinstance(lfs, dict) else None
    if entry is None:
        raise DownloadRefused("MODEL_NOT_FOUND_AT_PUBLISHER", 404)
    if not isinstance(stated, str) or not _SHA.fullmatch(stated) or type(size) is not int or not 0 < size <= MAX_MODEL_BYTES:
        raise DownloadRefused("PUBLISHER_ANSWER_INVALID", 502)
    if given is not None and given != stated:
        raise DownloadRefused("MODEL_FILE_DIGEST_DIFFERS", 409)
    card = about.get("cardData")
    licence = card.get("license") if isinstance(card, dict) else None
    return Offer(GGUF, _file_name(target), f"https://{HUGGING_FACE}/{match['repo']}/resolve/{commit}/{quote(path)}", stated,
                 PUBLISHER, size, licence=licence[:100] if isinstance(licence, str) else None)


def _stated_size(url: str, connect: Connector) -> int:
    """From the first byte only: many file servers do not answer HEAD."""
    with opened(url, connect=connect, headers={"Range": "bytes=0-0"}) as answer:
        raw = answer.headers.get("content-range", "").rpartition("/")[2] if answer.status == 206 \
            else answer.headers.get("content-length", "")
        if answer.status in (401, 403, 404):
            raise DownloadRefused("MODEL_NOT_FOUND_AT_PUBLISHER", 404)
        if answer.status not in (200, 206):
            raise DownloadRefused("DOWNLOAD_SERVER_REFUSED", 502)
    if not raw.isascii() or not raw.isdigit() or not 0 < int(raw) <= MAX_MODEL_BYTES:
        raise DownloadRefused("DOWNLOAD_SIZE_NOT_STATED", 502)
    return int(raw)


def gguf_offer(url: str, sha256: str | None, *, connect: Connector = connect_public) -> Offer:
    given = sha256.strip().lower().removeprefix("sha256:") if sha256 and sha256.strip() else None
    if given is not None and not _SHA.fullmatch(given):
        raise DownloadRefused("SHA256_INVALID", 422)
    url = url.strip()
    host, target = split_https(url)
    name = _file_name(target)
    found = _hugging_face(target, given, connect) if host == HUGGING_FACE else None
    if found is not None:
        return found
    if given is None:
        raise DownloadRefused("SHA256_NEEDED", 422)
    if urlsplit(url).query:  # it can carry a key, and the address is kept with the download
        raise DownloadRefused("DOWNLOAD_URL_INVALID", 422)
    return Offer(GGUF, name, url, given, PERSON, _stated_size(url, connect))
