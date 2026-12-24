# SPDX-License-Identifier: AGPL-3.0-only
"""Serve the existing PADOS API (``pados.api.app``) plus the prebuilt web UI, when the runtime ships it.

The UI is static files only (``<app root>/web-dist``, built with base ``/ui/``); every request it makes goes to
the same Core API on the same loopback origin. Binding is checked by Core's ``assert_localhost_binding``.
"""
from __future__ import annotations

import contextlib
import hmac
import os
import socket
import sys
import threading
import time
from functools import partial
from pathlib import Path
from typing import Any

from pados.acceptance_keys.origins import localhost_is_ours, take_ipv6_loopback
from pados.install.database import app_root

UI_MOUNT = "/ui"
MAX_CHALLENGE = 128
_STARTUP_FAILURE = 3  # the exit code of uvicorn.run
# Written by the launcher (`pados down`) with the instance id; the matching server shuts down gracefully (RC2 UX-2).
STOP_FILE = Path("state") / "api.stop"
# Read by the launcher: whether the name localhost leads to this very server, so that it sends nobody elsewhere.
LOCALHOST_FILE = Path("state") / "api.localhost"


def ui_directory(root: Path | None = None) -> Path | None:
    candidate = (root or app_root()) / "web-dist"
    return candidate if (candidate / "index.html").is_file() else None


def instance_proof(instance_id: str, challenge: str) -> str:
    """Shows the launcher that this is the server it started, and not another program that took the port."""
    return hmac.new(instance_id.encode(), challenge.encode(), "sha256").hexdigest()


def create_app(instance_id: str = "") -> Any:
    from fastapi import HTTPException

    from pados.api.app import create_app as create_core_app
    from pados.install.ui_files import UiFiles

    application = create_core_app()
    if instance_id:
        def prove(challenge: str) -> dict[str, str]:
            if len(challenge) > MAX_CHALLENGE:
                raise HTTPException(status_code=422)
            return {"proof": instance_proof(instance_id, challenge)}

        application.add_api_route("/health/instance", prove, methods=["GET"], include_in_schema=False)
    ui = ui_directory()
    if ui is not None:
        application.mount(UI_MOUNT, UiFiles(directory=ui, html=True), name="pados-ui")
    return application


def stop_requested(path: Path, instance_id: str) -> bool:
    """True only when the stop file names exactly this instance; another instance's request is ignored."""
    try:
        return path.read_text(encoding="utf-8").strip() == instance_id
    except OSError:
        return False


def watch_stop_file(server: Any, path: Path, instance_id: str, *, interval: float = 0.5) -> None:
    """Poll for this instance's stop request, then ask uvicorn to drain and exit (no forced termination)."""
    while not getattr(server, "should_exit", False):
        if stop_requested(path, instance_id):
            path.unlink(missing_ok=True)
            server.should_exit = True
            return
        time.sleep(interval)


def clear_stale_stop_request(path: Path, *, process_started_at: float) -> None:
    """Clear a request written before this process started: an interrupted `pados down` left it for an earlier server.

    A request written since this process started is kept: `pados down` may have issued it while this server was still
    importing and building its app, and dropping it would turn a graceful stop into a forced one (R19-7).
    """
    try:
        if path.stat().st_mtime < process_started_at:
            path.unlink(missing_ok=True)
    except OSError:
        return


def start_stop_watcher(server: Any, home: Path, instance_id: str, *, interval: float = 0.5,
                       process_started_at: float | None = None) -> threading.Thread:
    """Watch ``<home>/state/api.stop`` for this instance from now on, after clearing a request older than the process.

    A file for another instance is ignored by the watcher whatever its age, until the launcher overwrites it.
    """
    if process_started_at is not None:
        clear_stale_stop_request(home / STOP_FILE, process_started_at=process_started_at)
    watcher = threading.Thread(target=watch_stop_file, args=(server, home / STOP_FILE, instance_id),
                               kwargs={"interval": interval}, daemon=True, name="pados-stop-request")
    watcher.start()
    return watcher


def run(instance_id: str, home: Path | None = None) -> None:
    """Run in the foreground; ``instance_id`` is on the command line so the launcher can verify identity."""
    from pados.config import get_settings
    from pados.control.security import assert_localhost_binding
    from pados.install import postgres_users
    from pados.install.envfile import is_managed
    from pados.operability.log_settings import server_log

    settings = get_settings()
    if home is not None and is_managed(os.environ):
        postgres_users.add(home, os.getpid())
    assert_localhost_binding(settings)
    with server_log("api", settings):  # around everything that logs: the launcher's own files stay small
        _serve(settings, instance_id, home)


def _serve(settings: Any, instance_id: str, home: Path | None) -> None:
    import psutil  # type: ignore[import-untyped]  # declared runtime dependency; no stubs are pinned
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(partial(create_app, instance_id), factory=True, host=settings.api_host,
                                           port=settings.api_port, log_level="info"))
    if home is not None:
        start_stop_watcher(server, home, instance_id, process_started_at=psutil.Process().create_time())
    sockets = loopback_sockets(settings.api_host, settings.api_port)
    if home is not None and sockets is not None:
        record_localhost(home, instance_id, settings.api_port)
    # uvicorn skips its main loop if the request arrives during startup, and still shuts down cleanly
    server.run(sockets=sockets)


def run_on_loopback(app: str, host: str, port: int, **options: Any) -> None:
    """``uvicorn.run`` for ``pados serve``, on both loopback addresses. It returns or exits as ``uvicorn.run`` does."""
    import uvicorn

    sockets = loopback_sockets(host, port)
    if sockets is None:
        uvicorn.run(app, host=host, port=port, **options)
        return
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, **options))
    with contextlib.suppress(KeyboardInterrupt):
        server.run(sockets=sockets)
    if not server.started:
        sys.exit(_STARTUP_FAILURE)


def record_localhost(home: Path, instance_id: str, port: int) -> None:
    path = home / LOCALHOST_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{instance_id} {'ours' if localhost_is_ours(port) else 'taken'}", encoding="utf-8")


def loopback_sockets(host: str, port: int) -> list[socket.socket] | None:
    """``127.0.0.1`` and ``[::1]``: browsers ask the second first for ``localhost``, so no other program may be there.

    ``None`` leaves the address to uvicorn, which reports a port in use as before."""
    if host not in {"127.0.0.1", "localhost"}:
        return None
    first = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":  # no other program may bind the same address beside us
            first.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            first.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        first.bind(("127.0.0.1", port))
        if sys.platform != "win32":
            first.listen(128)  # a bound address that nobody listens at can be taken by a second program there
    except OSError:
        first.close()
        return None
    second = take_ipv6_loopback(port)
    return [first] if second is None else [first, second]
