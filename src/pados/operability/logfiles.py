# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded log files for the PADOS servers.

Whatever a server writes to standard output and standard error goes line by line, redacted, into numbered segments
``pados-<component>.<number>.log``. A segment is never renamed, so this also works on Windows, where a file that is
open cannot be renamed; when a new segment starts, the oldest ones of the SAME component beyond the limit are removed.
No other file is ever removed: logs of earlier versions, evidence, audit records and research material do not match.

The launchers redirect the original streams into files of their own and look there for the reason of a failed start. So
the first ``PASSED_THROUGH`` bytes still go there; after that only the segments grow. At a terminal everything stays
visible. A log that cannot be written never stops the server: lines are counted as lost instead.
"""
from __future__ import annotations

import io
import os
import re
import sys
import threading
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import IO, BinaryIO, TextIO, cast

from pados.operability.redaction import MAX_TEXT, redact_exception, redact_text

PASSED_THROUGH = 256 * 1024
MIN_BYTES, MAX_BYTES = 64 * 1024, 1024 * 1024 * 1024
MIN_FILES, MAX_FILES = 2, 100
_COMPONENT = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
_SEGMENT = re.compile(r"^pados-([a-z][a-z0-9-]{0,30})\.(\d{6,12})\.log$")
_ENDED = "[the rest of this output is in the numbered pados-*.log files]\n"


@dataclass(frozen=True)
class LogPolicy:
    directory: Path
    max_bytes: int  # of one segment
    files: int  # segments kept per component, the current one included

    def __post_init__(self) -> None:
        if not MIN_BYTES <= self.max_bytes <= MAX_BYTES or not MIN_FILES <= self.files <= MAX_FILES:
            raise ValueError("PADOS_LOG_LIMITS_INVALID")


@dataclass(frozen=True)
class Segment:
    component: str
    number: int
    path: Path
    size: int
    modified: float


def segments(directory: Path) -> list[Segment]:
    """Every segment in the directory, oldest first per component. Links are not segments."""
    found = []
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return []
    for entry in entries:
        match = _SEGMENT.fullmatch(entry.name)
        if match is None:
            continue
        try:
            if entry.is_file(follow_symlinks=False):
                info = entry.stat(follow_symlinks=False)
                found.append(Segment(match[1], int(match[2]), Path(entry.path), info.st_size, info.st_mtime))
        except OSError:  # removed by its own server between the listing and here
            continue
    return sorted(found, key=lambda item: (item.component, item.number))


class SegmentWriter:
    """Appends whole lines to the current segment and starts the next one when it is full."""

    def __init__(self, component: str, policy: LogPolicy) -> None:
        if not _COMPONENT.fullmatch(component):
            raise ValueError("LOG_COMPONENT_INVALID")
        self._component, self._policy = component, policy
        self._lock = threading.Lock()
        self._file: BinaryIO | None = None
        self._size = 0
        self.lost_lines = 0

    def write(self, line: str) -> None:
        data = line.encode("utf-8", errors="replace")
        with self._lock:
            try:
                if self._file is None or self._size + len(data) > self._policy.max_bytes:
                    self._next()
                assert self._file is not None
                self._file.write(data)
                self._size += len(data)
            except OSError:  # a full or missing disk: the server goes on, and the next line tries again
                self.lost_lines += 1
                self._drop()

    def _next(self) -> None:
        self._drop()
        self._policy.directory.mkdir(parents=True, exist_ok=True)
        own = [item for item in segments(self._policy.directory) if item.component == self._component]
        number = own[-1].number + 1 if own else 1
        while self._file is None:
            path = self._policy.directory / f"pados-{self._component}.{number:06d}.log"
            try:
                descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
            except FileExistsError:  # a second server of the same kind took this number
                number += 1
                continue
            self._file = os.fdopen(descriptor, "wb", buffering=0)
        self._size = 0
        for old in own[:max(0, len(own) + 1 - self._policy.files)]:
            try:
                old.path.unlink()
            except OSError:  # still open somewhere (Windows): it goes when the next segment starts
                continue

    def _drop(self) -> None:
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                self.lost_lines += 1
            self._file = None

    def close(self) -> None:
        with self._lock:
            self._drop()


class LogStream(io.TextIOBase):
    """Stands in for ``sys.stdout`` or ``sys.stderr`` of a server."""

    def __init__(self, original: TextIO | None, writer: SegmentWriter) -> None:
        self._original, self._writer = original, writer
        self._terminal = original is not None and original.isatty()
        self._left = PASSED_THROUGH
        self._partial = ""
        self._stream_lock = threading.Lock()

    @property
    def encoding(self) -> str:  # type: ignore[override]
        return getattr(self._original, "encoding", None) or "utf-8"

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return self._terminal

    def fileno(self) -> int:
        if self._original is None:
            raise io.UnsupportedOperation("fileno")
        return self._original.fileno()

    def write(self, text: str) -> int:
        with self._stream_lock:
            *lines, self._partial = (self._partial + text).split("\n")
            if len(self._partial) > MAX_TEXT:  # output without line ends must not collect in memory
                lines, self._partial = [*lines, self._partial], ""
            for line in lines:
                self._line(redact_text(line) + "\n")
        return len(text)

    def _line(self, line: str) -> None:
        self._writer.write(line)
        if self._original is None or self._left <= 0:
            return
        if not self._terminal:
            self._left -= len(line.encode("utf-8", errors="replace"))
        try:
            self._original.write(line if self._left > 0 else _ENDED)
            self._original.flush()
        except (OSError, ValueError):  # the launcher's window or file is gone; the segments still have the line
            self._original = None

    def flush(self) -> None:
        """Lines are written at once; an unfinished line waits for its end so that no half secret passes."""

    def finish(self) -> None:
        with self._stream_lock:
            if self._partial:
                self._line(redact_text(self._partial) + "\n")
                self._partial = ""


def _redacted_traceback(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
    """``sys.excepthook`` of a server that failed. Each frame and each message is redacted as a whole."""
    if sys.stderr is not None:
        sys.stderr.write("".join(redact_text(part) for part in traceback.format_exception(kind, error, trace)))


@contextmanager
def captured_output(component: str, policy: LogPolicy) -> Iterator[SegmentWriter]:
    """Send this process's output through the bounded log while a server runs. Files appear with the first line."""
    writer, before = SegmentWriter(component, policy), (sys.stdout, sys.stderr)
    streams = LogStream(sys.stdout, writer), LogStream(sys.stderr, writer)
    sys.stdout, sys.stderr = cast(TextIO, streams[0]), cast(TextIO, streams[1])
    try:
        yield writer
    except BaseException as error:
        # The interpreter prints a traceback only after the streams are restored, into a file of the launcher: it has to
        # be redacted there too. The hook is set now because Typer sets its own when a command starts.
        if not isinstance(error, (KeyboardInterrupt, SystemExit)):
            sys.excepthook = _redacted_traceback
            streams[1].write(f"server ended: {redact_exception(error)}\n")
        raise
    finally:
        sys.stdout, sys.stderr = before
        for stream in streams:
            stream.finish()
        writer.close()


def pump(source: IO[bytes], writer: SegmentWriter, watch: Callable[[str], None] = lambda _: None) -> threading.Thread:
    """Copy the output of a child program into the bounded log until the program closes it. ``watch`` sees every line too."""

    def copy() -> None:
        stream = LogStream(None, writer)
        with io.TextIOWrapper(source, encoding="utf-8", errors="replace") as text:
            while part := text.readline(MAX_TEXT):
                stream.write(part)
                watch(part)
        stream.finish()
        writer.close()

    thread = threading.Thread(target=copy, name="pados-child-log", daemon=True)
    thread.start()
    return thread
