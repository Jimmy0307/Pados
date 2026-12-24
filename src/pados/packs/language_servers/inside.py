# SPDX-License-Identifier: AGPL-3.0-only
"""Runs inside the sandbox: starts the language server, asks it, and writes what it answered to ``answer.json``.

``python -I client/inside.py`` in a folder with ``client/job.json`` (made by ``session.py``) and the copy ``project/``. This
is a convenience, not a guard: the server runs behind the same boundary and could write the answer itself. PADOS therefore
checks the answer outside again (``answer.py``) and believes nothing in it but what a server may say.
"""
from __future__ import annotations

import errno
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # isolated mode leaves this folder out
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from protocol import ENCODINGS, Frames, ProtocolError, answer_to, frame, units  # type: ignore[import-not-found]
else:
    from pados.packs.language_servers.protocol import (
        ENCODINGS,
        Frames,
        ProtocolError,
        answer_to,
        frame,
        units,
    )

ANSWER_MAX = 6 * 1024 * 1024  # characters of the answer that are kept
MESSAGE_CHARS, URI_CHARS, ERROR_TAIL = 2000, 4096, 2000
QUIET_SECONDS, ROUNDS_MAX = 0.4, 8
TOO_MANY = "TOO_MANY_PROGRAMS"
_PASSED = ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LANG",
           "NUMBER_OF_PROCESSORS")
# How Go, Node.js, Python and the C library say that the system refused another program or thread.
_REFUSED = re.compile(rb"Resource temporarily unavailable|errno=11\b|\bEAGAIN\b|can't start new thread|failed to create new OS thread")
_LATER = {"diagnosticProvider": "textDocument/diagnostic"}  # what a server may announce after the start
_ASK_AGAIN = frozenset({-32800, -32801, -32802})  # cancelled, content modified, server cancelled


class Ended(Exception):
    """The conversation is over: DIED, TIMEOUT, PROTOCOL or NOT_SUPPORTED, with a closed detail."""

    def __init__(self, state: str, detail: str = "") -> None:
        super().__init__(state)
        self.state, self.detail = state, detail


class Failed(Exception):
    """The server answered one question with an error."""

    def __init__(self, code: int) -> None:
        super().__init__(str(code))
        self.code = code


def _environment() -> dict[str, str]:
    kept = {key: value for key, value in os.environ.items() if key.upper() in _PASSED}
    system = os.path.join(kept.get("SYSTEMROOT", ""), "System32") if sys.platform == "win32" else "/nonexistent"
    return {**kept, "PATH": system}


class Server:
    """One running server. Threads read and write, so neither a full pipe nor a flood of errors can stop the clock."""

    def __init__(self, job: dict[str, Any], folder: Path) -> None:
        self.job, self.folder, self.deadline = job, folder, time.monotonic() + float(job["seconds"])
        self.number, self.working, self.asked_to_edit = 0, set[str](), 0
        self.errors, self.registered, self.too_many = b"", set[str](), False
        self._inbox: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1000)
        self._outbox: queue.Queue[bytes] = queue.Queue()
        try:
            self.process = subprocess.Popen(job["server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                            cwd=folder, env=_environment(), bufsize=0)
        except OSError as exc:
            raise Ended("DIED", TOO_MANY if exc.errno == errno.EAGAIN else "NOT_STARTED") from None
        self._threads = [threading.Thread(target=work, daemon=True) for work in (self._drain, self._read, self._write)]
        try:
            for thread in self._threads:
                thread.start()
        except RuntimeError:
            self.process.kill()
            raise Ended("DIED", TOO_MANY) from None

    # -- threads -----------------------------------------------------------------------------------------------------
    def _read(self) -> None:
        frames, stream = Frames(), self.process.stdout
        assert stream is not None
        try:
            while chunk := os.read(stream.fileno(), 65536):
                for message in frames.feed(chunk):
                    self._inbox.put(("message", message))
            self._inbox.put(("end", ""))
        except ProtocolError as exc:
            self._inbox.put(("broken", exc.code))
        except OSError:
            self._inbox.put(("end", ""))

    def _write(self) -> None:
        stream = self.process.stdin
        assert stream is not None
        try:
            while True:
                left = memoryview(self._outbox.get())
                while left:
                    left = left[stream.write(left) or 0:]
        except (OSError, ValueError):
            return  # the reader sees the end

    def _drain(self) -> None:
        stream = self.process.stderr
        assert stream is not None
        try:
            while chunk := os.read(stream.fileno(), 65536):
                seen = self.errors + chunk
                self.too_many = self.too_many or _REFUSED.search(seen) is not None  # the first lines say it, and only the last are kept
                self.errors = seen[-ERROR_TAIL:]
        except OSError:
            return

    def end(self) -> None:
        self.process.kill()
        self._threads[0].join(1.0)  # the last words of a server that ended by itself

    # -- messages ----------------------------------------------------------------------------------------------------
    def say(self, method: str, params: dict[str, Any]) -> None:
        self._outbox.put(frame({"method": method, "params": params}))

    def _progress(self, params: object) -> None:
        value = params.get("value") if isinstance(params, dict) else None
        if not isinstance(params, dict) or not isinstance(value, dict) or not isinstance(params.get("token"), str | int):
            return
        work = repr(params["token"])[:200]
        if value.get("kind") == "end":
            self.working.discard(work)
        elif value.get("kind") == "begin" and len(self.working) < 1000:
            self.working.add(work)

    def _registers(self, params: object) -> None:
        items = params.get("registrations") if isinstance(params, dict) else None
        for item in items[:1000] if isinstance(items, list) else []:
            if isinstance(item, dict) and item.get("method") in _LATER.values():
                self.registered.add(item["method"])

    def _heard(self, message: dict[str, Any]) -> None:
        """A request or a notification of the server."""
        method = message.get("method")
        if "id" not in message:
            if method == "$/progress":
                self._progress(message.get("params"))
            return
        if not isinstance(message["id"], str | int):
            raise Ended("PROTOCOL", "MESSAGE_INVALID")
        if method == "client/registerCapability":
            self._registers(message.get("params"))
        self.asked_to_edit += method == "workspace/applyEdit"
        self._outbox.put(frame({"id": message["id"], **answer_to(method, message.get("params"), settings=self.job["settings"],
                                                                 folder=self.folder.as_uri())}))

    def _next(self, until: float) -> dict[str, Any] | None:
        """The next message, or None when ``until`` is over."""
        limit = min(until, self.deadline)
        try:
            what, found = self._inbox.get(timeout=max(0.0, limit - time.monotonic()))
        except queue.Empty:
            if time.monotonic() >= self.deadline:
                raise Ended("TIMEOUT") from None
            return None
        if what == "message":
            return dict(found)
        self._inbox.put((what, found))  # stays true for whoever asks next
        raise Ended("PROTOCOL", found) if what == "broken" else Ended("DIED", "ENDED_BY_ITSELF")

    def ask(self, method: str, params: dict[str, Any], *, seconds: float = 1e9) -> Any:
        self.number += 1
        number = self.number
        self._outbox.put(frame({"id": number, "method": method, "params": params}))
        until = time.monotonic() + seconds
        while True:
            message = self._next(until)
            if time.monotonic() >= self.deadline:  # also when it talks without an end
                raise Ended("TIMEOUT")
            if message is None or time.monotonic() >= until:
                raise Failed(0)
            if "method" in message:
                self._heard(message)
            elif type(message.get("id")) is int and message["id"] == number:  # a late answer to an old question is dropped
                error = message.get("error")
                if error is not None or "result" not in message:
                    code = error.get("code") if isinstance(error, dict) else None
                    raise Failed(code if type(code) is int else 0)
                return message["result"]

    def settle(self, seconds: float = 60.0) -> bool:
        """Waits until the server says nothing for a moment and has no work open that it announced."""
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            message = self._next(time.monotonic() + QUIET_SECONDS)
            if message is None and not self.working:
                return True
            if message is not None and "method" in message:
                self._heard(message)
        return False

    # -- files -------------------------------------------------------------------------------------------------------
    def uri(self, path: str) -> str:
        return (self.folder / path).as_uri()

    def open(self, path: str) -> None:
        text = (self.folder / path).read_bytes().decode("utf-8-sig")
        self.say("textDocument/didOpen", {"textDocument": {"uri": self.uri(path), "version": 1, "text": text,
                                                           "languageId": self.job["languages"][os.path.splitext(path)[1].lower()]}})

    def close(self, path: str) -> None:
        self.say("textDocument/didClose", {"textDocument": {"uri": self.uri(path)}})


# --- reading answers ----------------------------------------------------------------------------------------------------
def _place(uri: object, found: object) -> list[Any] | None:
    """``[uri, line, character, end line, end character]``, or None when it is no place."""
    try:
        numbers = [found[end][part] for end in ("start", "end") for part in ("line", "character")]  # type: ignore[index]
    except (TypeError, KeyError):
        return None
    if not isinstance(uri, str) or len(uri) > URI_CHARS or any(type(item) is not int or not 0 <= item < 2**31 for item in numbers):
        return None
    return [uri, *numbers]


def places(result: object) -> tuple[list[list[Any]], int]:
    """Locations and links to locations, each once, and how many could not be used."""
    items = result if isinstance(result, list) else [] if result is None else [result]
    found: dict[str, list[Any]] = {}
    bad = 0
    for item in items:
        link = isinstance(item, dict) and "targetUri" in item
        made = _place(item.get("targetUri" if link else "uri"), item.get("targetSelectionRange" if link else "range")) \
            if isinstance(item, dict) else None
        if made is None:
            bad += 1
        else:
            found.setdefault(json.dumps(made), made)
    return [found[key] for key in sorted(found)], bad


def problems(result: object) -> tuple[list[list[Any]], int]:
    """``[line, character, end line, end character, severity, code, message]`` for each problem of one file."""
    items = result.get("items") if isinstance(result, dict) and result.get("kind") == "full" else None
    if not isinstance(items, list):
        raise Failed(0)  # never the same as "no problem"
    found, bad = [], 0
    for item in items:
        place = _place("", item.get("range")) if isinstance(item, dict) else None
        if place is None or not isinstance(item.get("message"), str):
            bad += 1
            continue
        code, severity = item.get("code"), item.get("severity", 1)
        found.append([*place[1:], severity if type(severity) is int and 1 <= severity <= 4 else 1,
                      str(code)[:100] if isinstance(code, str | int) else "", item["message"][:MESSAGE_CHARS]])
    return sorted(found, key=json.dumps), bad


# --- the two conversations ----------------------------------------------------------------------------------------------
class Kept:
    """What is written out, with a bound on its size."""

    def __init__(self) -> None:
        self.size, self.full = 0, False

    def take(self, items: list[list[Any]]) -> list[list[Any]]:
        kept = []
        for item in items:
            self.size += len(json.dumps(item))
            if self.size > ANSWER_MAX:
                self.full = True
                break
            kept.append(item)
        return kept


_CAPABILITIES = {
    "general": {"positionEncodings": list(ENCODINGS)}, "window": {"workDoneProgress": True},
    "workspace": {"configuration": True, "workspaceFolders": True, "applyEdit": False, "diagnostics": {"refreshSupport": True}},
    "textDocument": {"synchronization": {}, "definition": {"linkSupport": True}, "references": {}, "diagnostic": {"dynamicRegistration": True}}}


def begin(server: Server, out: dict[str, Any], needed: tuple[str, ...]) -> None:
    root = server.folder.as_uri()
    try:
        found = server.ask("initialize", {"processId": None, "clientInfo": {"name": "PADOS"}, "rootUri": root, "capabilities": _CAPABILITIES,
                                          "initializationOptions": server.job["options"], "workspaceFolders": [{"uri": root, "name": "project"}]})
    except Failed:
        raise Ended("NOT_SUPPORTED", "initialize") from None
    able = found.get("capabilities") if isinstance(found, dict) else None
    if not isinstance(able, dict):
        raise Ended("PROTOCOL", "MESSAGE_INVALID")
    if (encoding := able.get("positionEncoding", "utf-16")) not in ENCODINGS:
        raise Ended("PROTOCOL", "POSITION_ENCODING_UNKNOWN")
    out["encoding"] = encoding
    server.say("initialized", {})
    missing = [name for name in needed if able.get(name) in (None, False)]
    if missing:
        server.settle()  # some servers announce what they can do only now
    for name in missing:
        if _LATER.get(name) not in server.registered:
            raise Ended("NOT_SUPPORTED", name)


def _asked_until_stable(ask: Callable[[], Any], server: Server) -> tuple[Any, bool]:
    """The same answer twice in a row, with no announced work left. A server that is still reading the project answers with
    the part it knows, and nothing in the protocol says so."""
    last: Any = None
    for number in range(ROUNDS_MAX):
        try:
            found = ask()
        except Failed as exc:
            if exc.code not in _ASK_AGAIN:
                raise
            found = None
        quiet = server.settle()
        if quiet and number and found is not None and found == last:
            return found, True
        last = found if found is not None else last
    return last, False


def find_places(server: Server, out: dict[str, Any], kept: Kept) -> None:
    job = server.job["places"]
    begin(server, out, ("definitionProvider", "referencesProvider"))
    for path in (job["file"], *job["open"]):
        server.open(path)
    server.settle()
    where = {"textDocument": {"uri": server.uri(job["file"])},
             "position": {"line": job["line"], "character": units(job["before"], out["encoding"])}}
    for name, extra in (("definition", {}), ("references", {"context": {"includeDeclaration": True}})):
        def ask(method: str = f"textDocument/{name}", more: dict[str, Any] = extra) -> tuple[list[list[Any]], int]:
            return places(server.ask(method, {**where, **more}))
        try:
            found, stable = _asked_until_stable(ask, server)
        except Failed:
            out["failed"].append(name)
            continue
        if found is None:
            out["failed"].append(name)
            continue
        out[name], out["unusable"] = kept.take(found[0]), out["unusable"] + found[1]
        if not stable:
            out["unsettled"].append(name)


def _pull(server: Server, path: str) -> tuple[list[list[Any]], int]:
    for _ in range(4):
        try:
            return problems(server.ask("textDocument/diagnostic", {"textDocument": {"uri": server.uri(path)}}, seconds=120.0))
        except Failed as exc:
            if exc.code not in _ASK_AGAIN:
                raise
        server.settle(5.0)
    raise Failed(0)


def _problems_of(server: Server, path: str) -> tuple[list[list[Any]], int] | None:
    server.open(path)
    try:
        return _pull(server, path)
    except Failed:
        return None
    finally:
        server.close(path)


def find_problems(server: Server, out: dict[str, Any], kept: Kept) -> None:
    files = server.job["problems"]["files"]
    begin(server, out, ("diagnosticProvider",))
    _problems_of(server, files[0])  # makes the server read its settings and the project before the first answer that counts
    server.settle()
    for path in files:
        found = _problems_of(server, path)
        if found is None:
            continue
        rows = kept.take(found[0])
        if kept.full:
            return
        out["problems"][path] = rows
        out["unusable"] += found[1]
        out["unconfirmed"] += 1
    _confirm(server, out, kept)


def _confirm(server: Server, out: dict[str, Any], kept: Kept) -> None:
    """Asks for every file again, now that the server has seen all of them. What the end of the time leaves stays counted as not
    confirmed. Of two different answers the later one is kept, because the server knew more then."""
    for path, first in list(out["problems"].items()):
        try:
            again = _problems_of(server, path)
        except Ended as exc:
            if exc.state != "TIMEOUT":
                raise
            return  # every file has an answer, so the time was not over for the question itself
        if again is None or again[0] != first:
            out["unsettled"].append(path)
            rows = kept.take(again[0]) if again is not None else first
            if kept.full:
                return
            out["problems"][path] = rows
        out["unconfirmed"] -= 1


def converse(job: dict[str, Any], folder: Path) -> dict[str, Any]:
    out: dict[str, Any] = {"state": "DONE", "detail": "", "encoding": "utf-16", "definition": [], "references": [], "problems": {},
                           "failed": [], "unsettled": [], "unconfirmed": 0, "unusable": 0, "full": False, "asked_to_edit": 0, "errors": ""}
    kept, server = Kept(), None
    try:
        server = Server(job, folder)
        (find_places if "places" in job else find_problems)(server, out, kept)
    except Ended as exc:
        out["state"], out["detail"] = exc.state, exc.detail
    if server is not None:
        server.end()
        if out["state"] == "DIED" and server.too_many:
            out["detail"] = TOO_MANY
        out["asked_to_edit"] = min(server.asked_to_edit, 1_000_000)
        out["errors"] = server.errors.decode("utf-8", "replace") if out["state"] != "DONE" else ""
    return {**out, "full": kept.full}


def main() -> int:
    here = Path.cwd()
    job = json.loads((here / "client" / "job.json").read_text(encoding="utf-8"))
    made = json.dumps(converse(job, here / "project"))
    (here / "answer.json").write_text(made, encoding="ascii")
    sys.stdout.flush()
    os._exit(0)  # a thread that still waits for the server must not hold the process


if __name__ == "__main__":
    main()
