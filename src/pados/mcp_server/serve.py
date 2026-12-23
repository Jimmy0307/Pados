# SPDX-License-Identifier: AGPL-3.0-only
"""``pados mcp serve``: one connection on standard input and output, until the client closes it.

Standard output carries protocol messages only: the real stream is taken away first, so a stray ``print`` of any library
goes to standard error instead of into the protocol.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import BinaryIO

from pados.config import get_settings
from pados.extensions.store import ExtensionError
from pados.mcp_server.clients import ClientStore
from pados.mcp_server.data import ControlData, ProjectData
from pados.mcp_server.host import INSTRUCTIONS, PadosToolHost
from pados.mcp_server.protocol import MAX_REQUEST_BYTES, McpServer

TOKEN_ENV = "PADOS_MCP_TOKEN"  # noqa: S105 - the name of a variable, not a value
CONFIG_ENV = "PADOS_CONFIG_FILE"
MAX_TOKEN_BYTES = 256


def read_token(token_file: Path | None) -> str:
    """From the named file, else from the environment; removed there, so no child process inherits it."""
    given = os.environ.pop(TOKEN_ENV, "")
    if token_file is None:
        token = given.strip()
    else:
        try:
            with token_file.open("rb") as handle:
                token = handle.read(MAX_TOKEN_BYTES).decode("ascii").strip()
        except (OSError, UnicodeDecodeError):
            raise ExtensionError("MCP_TOKEN_FILE_UNREADABLE") from None
    if not token:
        raise ExtensionError("MCP_TOKEN_MISSING")
    return token


def use_configuration(config: Path | None) -> None:
    """Settle which PADOS this is. The client starts the server in a folder of its own choice, and a ``.env`` that lies
    there, for example in a downloaded repository, must not decide which database PADOS opens."""
    if config is not None:
        if not config.is_absolute() or not config.is_file():
            raise ExtensionError("MCP_CONFIG_FILE_INVALID")
        os.environ[CONFIG_ENV] = str(config)
        os.chdir(config.parent)  # relative places in the settings mean this checkout
        get_settings.cache_clear()
    elif not os.environ.get(CONFIG_ENV, "").strip():
        raise ExtensionError("MCP_CONFIG_FILE_REQUIRED")


def _version() -> str:
    from pados.versions import version_report

    return str(version_report()["product"]["version"])[:40]


def run_loop(server: McpServer, source: BinaryIO, sink: BinaryIO) -> None:
    while True:
        line = source.readline(MAX_REQUEST_BYTES + 1)
        if not line:
            return
        if len(line) > MAX_REQUEST_BYTES:
            while line and not line.endswith(b"\n"):  # skip the rest of this message, keep the connection
                line = source.readline(MAX_REQUEST_BYTES + 1)
            reply: bytes | None = server.too_large()
        elif not line.strip():
            continue
        else:
            reply = server.handle(line)
        if reply is not None:
            sink.write(reply)
            sink.flush()


def serve(token: str, *, data: ProjectData | None = None) -> None:
    settings = get_settings()
    clients = ClientStore(Path(settings.extensions_dir))
    host = PadosToolHost(lambda: clients.authenticate(token), data or ControlData(settings))
    server = McpServer(host, name="pados", version=_version(), instructions=INSTRUCTIONS)
    sink = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    try:
        run_loop(server, sys.stdin.buffer, sink)
    except (BrokenPipeError, KeyboardInterrupt):
        return  # the client went away
    finally:
        try:
            sink.close()
        except OSError:
            pass
