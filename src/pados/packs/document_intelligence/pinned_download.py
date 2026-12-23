# SPDX-License-Identifier: AGPL-3.0-only
"""Download exactly one pinned file, or take it from a folder: the only network code of the local model.

A pinned file has an address, a size and a SHA-256 that ship with PADOS. Only HTTPS to ``ALLOWED_HOSTS`` is used, also
after a redirect; certificates are checked against the bundled list; no proxy, cookie, login or environment setting is
used, and the request says nothing about this computer. An unfinished download stays as ``<sha256>.part`` and goes on
where it stopped. Bytes become a file with a name only after the size and the hash are right.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import urljoin, urlsplit

import httpx

ALLOWED_HOSTS: Final = frozenset({"files.pythonhosted.org", "huggingface.co"})
ALLOWED_SUFFIX: Final = ".hf.co"  # where huggingface.co sends a download
_HOST: Final = re.compile(r"[a-z0-9.-]+")  # nothing that two readers of an address could understand differently
MAX_REDIRECTS: Final = 5
_CHUNK: Final = 1024 * 1024
_REDIRECTS: Final = frozenset({301, 302, 303, 307, 308})
_TIMEOUT: Final = httpx.Timeout(60.0, connect=15.0)

Progress = Callable[[str, int, int], None]  # name, bytes so far, all bytes


class DownloadError(RuntimeError):
    """Only a closed code: no address, path or server text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class PinnedFile:
    name: str
    url: str
    size: int
    sha256: str


def allowed(url: str) -> bool:
    """HTTPS on the standard port of a pinned host, without a login in the address."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return False
    return (parts.scheme == "https" and port in (None, 443) and parts.username is None and parts.password is None
            and _HOST.fullmatch(host) is not None and (host in ALLOWED_HOSTS or host.endswith(ALLOWED_SUFFIX)))


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(transport=transport, timeout=_TIMEOUT, follow_redirects=False, trust_env=False,
                        headers={"User-Agent": "component-download/1", "Accept-Encoding": "identity"})


def _digest(path: Path) -> tuple[int, str]:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


def part_path(folder: Path, item: PinnedFile) -> Path:
    return folder / f"{item.sha256}.part"


def _have(part: Path, item: PinnedFile) -> int:
    """Usable bytes of an earlier attempt. Anything but a plain file of a sensible size is not touched or not used."""
    try:
        info = part.lstat()
    except FileNotFoundError:
        return 0
    if not stat.S_ISREG(info.st_mode):
        raise DownloadError("COMPONENT_FOLDER_UNSAFE")
    return info.st_size if info.st_size <= item.size else 0


def _receive(response: httpx.Response, part: Path, item: PinnedFile, start: int, progress: Progress) -> None:
    done = start
    with part.open("r+b" if start else "wb") as out:
        out.seek(start)
        for chunk in response.iter_raw():  # as it arrives, so that a broken connection loses nothing
            done += len(chunk)
            if done > item.size:
                raise DownloadError("DOWNLOAD_SIZE_MISMATCH")
            out.write(chunk)
            progress(item.name, done, item.size)
        out.truncate()
    if done != item.size:
        raise DownloadError("DOWNLOAD_INTERRUPTED")


def _resumes(response: httpx.Response, start: int, item: PinnedFile) -> bool:
    return (response.status_code == 206
            and response.headers.get("content-range", "") == f"bytes {start}-{item.size - 1}/{item.size}")


def _fetch(client: httpx.Client, part: Path, item: PinnedFile, progress: Progress) -> None:
    url, start = item.url, _have(part, item)
    if start == item.size:
        return
    for _ in range(MAX_REDIRECTS + 1):
        if not allowed(url):
            raise DownloadError("DOWNLOAD_HOST_REFUSED")
        headers = {"Range": f"bytes={start}-"} if start else {}
        with client.stream("GET", url, headers=headers) as response:
            if response.status_code in _REDIRECTS:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            if start and _resumes(response, start, item):
                return _receive(response, part, item, start, progress)
            if response.status_code == 200:  # a fresh answer, also when the server ignored the range
                return _receive(response, part, item, 0, progress)
            raise DownloadError("DOWNLOAD_REFUSED_BY_SERVER")
    raise DownloadError("DOWNLOAD_HOST_REFUSED")


def _finish(part: Path, item: PinnedFile) -> Path:
    if _digest(part) != (item.size, item.sha256):
        part.unlink(missing_ok=True)  # wrong bytes are of no use to a later attempt
        raise DownloadError("DOWNLOAD_HASH_MISMATCH")
    return part


def download(item: PinnedFile, folder: Path, progress: Progress, *,
             transport: httpx.BaseTransport | None = None) -> Path:
    """The verified file in ``folder``, still under its ``.part`` name. ``transport`` is for tests."""
    part = part_path(folder, item)
    try:
        with _client(transport) as client:
            _fetch(client, part, item, progress)
        return _finish(part, item)
    except (httpx.HTTPError, httpx.InvalidURL):
        raise DownloadError("DOWNLOAD_INTERRUPTED") from None
    except OSError:
        raise DownloadError("COMPONENT_FOLDER_UNWRITABLE") from None


def _offline_source(item: PinnedFile, source: Path) -> Path | None:
    """The file under its own name or its last name part: a browser saves ``onnx/model.onnx`` as ``model.onnx``."""
    names = (item.name, item.name.rpartition("/")[2])
    return next((path for name in names if (path := source.joinpath(*name.split("/"))).is_file()), None)


def take_from_folder(item: PinnedFile, source: Path, folder: Path, progress: Progress) -> Path:
    """The same file from a folder the person filled elsewhere. It passes the same check; no network is used."""
    found = _offline_source(item, source)
    if found is None:
        raise DownloadError("OFFLINE_FILE_MISSING")
    part, done = part_path(folder, item), 0
    try:
        _have(part, item)
        with found.open("rb") as reader, part.open("wb") as out:
            while chunk := reader.read(_CHUNK):
                done += len(chunk)
                if done > item.size:
                    break
                out.write(chunk)
                progress(item.name, done, item.size)
            out.flush()
            os.fsync(out.fileno())
        return _finish(part, item)
    except OSError:
        raise DownloadError("COMPONENT_FOLDER_UNWRITABLE") from None
