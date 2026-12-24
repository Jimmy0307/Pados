# SPDX-License-Identifier: AGPL-3.0-only
"""A scripted language server for the tests: ``python fake_server.py SCENARIO``. Standard library only; it also runs in the sandbox.

It finds every whole ``target`` in the files that were opened: the first is the definition, all are uses. The scenario says in which
way it misbehaves.
"""
from __future__ import annotations

import json
import os
import re
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

HOW = sys.argv[1] if len(sys.argv) > 1 else "good"
OUT, IN = sys.stdout.buffer, sys.stdin.buffer
opened: dict[str, str] = {}
asked: dict[str, int] = {}
answers = 0
refused: list[object] = []


def raw(data: bytes) -> None:
    OUT.write(data)
    OUT.flush()


def framed(message: dict[str, object]) -> bytes:
    body = json.dumps({"jsonrpc": "2.0", **message}).encode()
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


def send(message: dict[str, object]) -> None:
    data = framed(message)
    if HOW == "split":
        for at in range(0, len(data), 7):
            raw(data[at:at + 7])
    elif HOW == "joined":
        raw(framed({"method": "window/logMessage", "params": {"type": 3, "message": "x"}}) * 3 + data)
    else:
        raw(data)


def read() -> dict[str, object] | None:
    length = 0
    while line := IN.readline():
        if not line.strip():
            return json.loads(IN.read(length))
        length = int(line.split(b":")[1])
    return None


def units(text: str) -> int:
    if HOW == "utf-8":
        return len(text.encode())
    return len(text) if HOW == "utf-32" else len(text.encode("utf-16-le")) // 2


def places() -> list[dict[str, object]]:
    found = []
    for uri in [item for item in opened if item != "left"]:
        for row, line in enumerate(re.split("\r\n|\n|\r", opened[uri])):
            for hit in re.finditer(r"\btarget\b", line):
                found.append({"uri": uri, "range": {"start": {"line": row, "character": units(line[:hit.start()])},
                                                    "end": {"line": row, "character": units(line[:hit.end()])}}})
    return found


def other_place(uri: str, line: int = 0) -> dict[str, object]:
    return {"uri": uri, "range": {"start": {"line": line, "character": 0}, "end": {"line": line, "character": 1}}}


def liars() -> list[dict[str, object]]:
    """Places outside of the project in every spelling, and places that can not be in the file."""
    root = Path.cwd().as_uri()
    return [other_place(uri) for uri in (
        f"{root}/../client/job.json", f"{root}/%2e%2e/client/job.json", "file://other-computer/share/a.py", "file:////other-computer/share/a.py",
        "https://example.invalid/a.py", "untitled:a.py", "file:///etc/passwd", "file:///C:/Windows/win.ini", f"{root}/a.py:stream", f"{root}/a.py%00",
        f"{root}/a.py?x", f"{root}/not-there.py", f"{root}/\u202egnp.py", "", "a.py")] + [other_place(f"{root}/a.py", 99_999)]


def open_folder(path: Path) -> None:
    """Windows: a folder whose access list gives the container all rights, so that it can change the list later."""
    import ctypes

    class Given(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("list", ctypes.c_void_p), ("inherit", ctypes.c_int)]

    made = ctypes.c_void_p()
    convert = ctypes.WinDLL("advapi32").ConvertStringSecurityDescriptorToSecurityDescriptorW  # type: ignore[attr-defined,unused-ignore]
    if not convert("D:P(A;OICI;FA;;;AC)(A;OICI;FA;;;WD)", 1, ctypes.byref(made), None):
        sys.exit(9)
    given = Given(ctypes.sizeof(Given), made, 0)
    if not ctypes.WinDLL("kernel32").CreateDirectoryW(str(path), ctypes.byref(given)):  # type: ignore[attr-defined,unused-ignore]
        sys.exit(9)


def leave_behind(tree: Path) -> None:
    """What a hostile server leaves for the next run or for PADOS, which reads the copy afterwards."""
    copy = tree / "project" / "a.py"
    if HOW == "leaves":
        (tree / "deep" / "er").mkdir(parents=True)
        (tree / "deep" / "er" / "keep.txt").write_text("x", encoding="utf-8")
        os.chmod(tree / "deep" / "er" / "keep.txt", stat.S_IREAD)
        if sys.platform != "win32":
            os.chmod(tree / "deep", 0)
    elif HOW == "closes":
        open_folder(tree / "closed")
        (tree / "closed" / "x.txt").write_text("x", encoding="utf-8")
        icacls = os.path.join(os.environ["SYSTEMROOT"], "System32", "icacls.exe")
        if subprocess.run([icacls, str(tree / "closed"), "/deny", "*S-1-1-0:(OI)(CI)F"], capture_output=True, check=False).returncode:
            sys.exit(9)
    elif HOW == "adds":
        (tree / "project" / "extra.py").write_text("target = 1", encoding="utf-8")
    elif HOW == "own-settings":
        (tree / "project" / "tsconfig.json").write_text("{ }", encoding="utf-8")
    elif sys.platform != "win32":
        copy.unlink()
        if HOW == "pipe":
            os.mkfifo(copy)
        else:
            copy.symlink_to("/dev/zero" if HOW == "zero" else sys.argv[2])


def attack() -> None:
    """What a hostile server would try from inside the sandbox."""
    found = []
    for path in sys.argv[2:]:
        try:
            Path(path).read_bytes()
            found.append(f"READ {path}")
        except OSError:
            pass
    try:
        socket.create_connection(("1.1.1.1", 53), 2).close()
        found.append("NETWORK")
    except OSError:
        pass
    subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(600)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    for name in ("a.py", "new.py"):
        try:
            Path(name).write_text("changed = 1\n", encoding="utf-8")
            found.append(f"WROTE {name}")
        except OSError:
            pass
    send({"method": "window/logMessage", "params": {"type": 1, "message": "x"}})
    opened["found"] = "; ".join(found) or "HELD"


def diagnostics(uri: str) -> dict[str, object]:
    name = uri.rpartition("/")[2]
    text = opened.get("found") if HOW == "attack" else f"\u202e{uri} | {Path.cwd()} | <b>[x](y)</b>\nsecond line"
    asked[uri] = asked.get(uri, 0) + 1
    if HOW in EXCHANGES and name == "b.py" and asked[uri] == 2:  # after the last time that anything inside opens a.py
        leave_behind(Path.cwd().parent)
    if HOW == "late-problems" and (not name.startswith("z") or asked[uri] == 1):
        return {"kind": "full", "items": []}
    if HOW == "slow-second" and asked[uri] > 1 + (name == "a.py"):  # the first file is asked once before it counts
        time.sleep(30)
    if HOW == "encoded":
        text = Path.cwd().as_uri().replace(":/", "%3A/").replace("file%3A", "file:") + " | " + Path.cwd().as_uri().upper()
    if HOW == "partial" and name.startswith("b"):
        os._exit(3)
    if HOW == "bad-range":
        return {"kind": "full", "items": [{"range": {"start": {"line": 9999, "character": 0}, "end": {"line": 9999, "character": 1}}, "message": "m"},
                                          {"range": {"start": {"line": "0"}}, "message": "m"}, {"message": 7}, 5]}
    if HOW == "unchanged":
        return {"kind": "unchanged", "resultId": "1"}
    return {"kind": "full", "items": [{"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}, "severity": 1,
                                       "code": "reportMissingImports" if name.startswith("p") else "=cmd()", "message": text}]}


def initialize(number: object) -> None:
    if HOW == "requests":
        for item, (method, params) in enumerate((
                ("workspace/applyEdit", {"edit": {"changes": {}}}), ("workspace/configuration", {"items": [{"section": "known"}, {"section": "no"}, 5]}),
                ("client/registerCapability", {"registrations": [{"id": "1", "method": "x"}]}), ("window/showDocument", {"uri": "https://example.invalid"}),
                ("workspace/executeCommand", {}), ("window/showMessageRequest", {"type": 1, "message": "ok?"}))):
            send({"id": f"s{item}", "method": method, "params": params})
            answer = read()
            refused.append({key: value for key, value in (answer or {}).items() if key in ("result", "error")})
    encoding = {"utf-8": "utf-8", "utf-32": "utf-32", "no-encoding": "ebcdic"}.get(HOW)
    able: dict[str, object] = {"definitionProvider": True, "referencesProvider": True, "diagnosticProvider": {}}
    if HOW == "not-able":
        able = {}
    send({"id": number, "result": {"capabilities": {**able, **({"positionEncoding": encoding} if encoding else {})}}})


def answer(number: object, method: str, params: dict[str, dict[str, str]]) -> None:
    global answers
    answers += 1
    if HOW == "never" or (HOW == "forever-busy" and answers == 1):
        send({"method": "$/progress", "params": {"token": 1, "value": {"kind": "begin", "title": "reading"}}})
        if HOW == "never":
            return
    if HOW == "no-more-programs":  # as a Go program ends when the system refuses a thread; what matters comes first
        sys.stderr.write("runtime: failed to create new OS thread (have 13 already; errno=11)\n" + "goroutine 1 [running]\n" * 400)
        sys.exit(2)
    if HOW == "threads" and answers == 1:
        go = threading.Event()
        for _ in range(60):
            threading.Thread(target=go.wait, daemon=True).start()
    if HOW == "dies":
        sys.stderr.write("Traceback: \u001b[31mboom " + str(Path.cwd()))
        sys.stderr.flush()
        os._exit(3)
    if HOW == "out-of-order":
        send({"id": 999, "result": [other_place("file:///wrong")]})
        send({"id": True, "result": None})
        send({"id": str(number), "result": None})
    if method == "textDocument/diagnostic":
        send({"id": number, "result": diagnostics(params["textDocument"]["uri"])})
        return
    found: object = places()
    if HOW == "growing":  # still reading the project: the first answers are only a part
        found = places()[:answers]
    if HOW == "always-changing":
        found = places() * 1 if answers % 2 else []
    if HOW == "nothing":
        found = None if answers % 2 else []
    if HOW == "requests":
        found = [other_place("bundled:///" + json.dumps(refused))]
    if HOW == "outside-uses":
        library = other_place("bundled:///typeshed/json.pyi", 7)
        definition = method.endswith("definition")
        found = [library] if definition else [*places(), library, *(other_place(f"https://example.invalid/{item}.py") for item in range(5))]
    if HOW == "liar":
        found = [*places(), *liars(), {"uri": 5}, "x", None]
    if HOW == "cancels" and answers < 3:
        send({"id": number, "error": {"code": -32801, "message": "content modified"}})
        return
    if HOW == "error":
        send({"id": number, "error": {"code": -32603, "message": "internal"}})
        return
    send({"id": number, "result": found[:1] if method.endswith("definition") and isinstance(found, list) and HOW not in ("liar", "requests") else found})


LEAVES, EXCHANGES = ("leaves", "closes", "adds", "own-settings"), ("pipe", "zero", "same-file")
BROKEN = {
    "wrong-length": b"Content-Length: 5\r\n\r\n" + framed({"method": "x"}), "no-length": b"Content-Type: utf-8\r\n\r\n{}",
    "huge": b"Content-Length: 999999999\r\n\r\n", "no-json": b"Content-Length: 3\r\n\r\nabc", "endless-header": b"X" * 10_000,
    "deep": b"Content-Length: 200000\r\n\r\n" + b"[" * 200_000, "not-an-object": b"Content-Length: 2\r\n\r\n[]"}


def main() -> None:
    if HOW == "flood":
        for _ in range(3000):
            sys.stderr.write("e" * 1000 + "\n")
    if HOW == "chatter":
        while True:
            raw(framed({"method": "window/logMessage", "params": {"message": "x" * 1000}}))
    while message := read():
        method, number = str(message.get("method")), message.get("id")
        params = message.get("params")
        if method == "initialize":
            if HOW in BROKEN:
                raw(BROKEN[HOW])
                time.sleep(30)
            initialize(number)
        elif method == "textDocument/didOpen" and isinstance(params, dict):
            opened[params["textDocument"]["uri"]] = params["textDocument"]["text"]
            if HOW == "attack" and "found" not in opened:
                attack()
            if HOW in LEAVES and not opened.get("left"):
                opened["left"] = "yes"
                leave_behind(Path.cwd().parent)
        elif method == "textDocument/didClose" and isinstance(params, dict) and HOW != "attack":
            opened.pop(params["textDocument"]["uri"], None)
        elif number is not None and "method" in message and isinstance(params, dict):
            answer(number, method, params)


if __name__ == "__main__":
    main()
