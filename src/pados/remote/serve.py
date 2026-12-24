# SPDX-License-Identifier: AGPL-3.0-only
"""Guarded launcher for the overlay-facing Remote Operations process.

``python -m pados.remote.serve [--port N]`` is the only supported way to serve
``/remote/v1`` on a non-loopback address. It loads ``PADOS_REMOTE_CONFIG``, runs
the deployment guard, creates the one listening socket itself bound to exactly
``bind_host`` (a literal loopback or private-overlay IP, never a wildcard),
verifies ``getsockname()``, records the listener attestation and hands only that
socket to a single-worker uvicorn server. When the keys belong to ``localhost``, it also holds both loopback addresses
of the port for its whole life, because a browser asks ``[::1]`` first, and it does not start beside another program
there. A private address with an https origin answers only what its TLS proxy forwards. A plain ``uvicorn`` launch has no
attestation, so its remote routes answer only on loopback.
"""
from __future__ import annotations

import argparse
import errno
import ipaddress
import socket
import sys
from collections.abc import Callable, Sequence
from typing import Any, Final

from pados.remote.config import RemoteConfig
from pados.remote.deployment import attest_listener, check_remote_deployment, classify_bind_address


REFUSED: Final = {
    "REMOTE_LOCALHOST_NAME_TAKEN": "another program answers at localhost on this port, and your browser would talk to it. "
                                   "Close it, or choose another port with `pados remote init --port`.",
    "REMOTE_PORT_DIFFERS": "the keys work only at the port of the configuration. Change it with `pados remote init --port`.",
}
_LOOPBACK = ("127.0.0.1", "::1")


class LaunchRefused(PermissionError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def bind_listener(host: str, port: int) -> socket.socket:
    """Create a listening TCP socket bound to exactly ``host`` and verify the bound address."""
    category = classify_bind_address(host)
    if category not in {"LOOPBACK", "PRIVATE_OVERLAY"}:
        raise LaunchRefused(f"REMOTE_BIND_REFUSED:{category}")
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:  # "localhost" is loopback but not a literal IP
        raise LaunchRefused("REMOTE_BIND_REFUSED:BIND_ADDRESS_MUST_BE_LITERAL_IP") from exc
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind((str(address), port))
        sock.set_inheritable(False)
        sock.listen(128)
        bound = ipaddress.ip_address(str(sock.getsockname()[0]).split("%", 1)[0])
        if bound != address:
            raise LaunchRefused("REMOTE_LISTENER_NOT_CONFIGURED_ADDRESS")
    except BaseException:
        sock.close()
        raise
    return sock


def _loopback_companions(config: RemoteConfig, port: int) -> list[socket.socket]:
    """The loopback addresses besides ``bind_host`` that the name ``localhost`` can lead to."""
    held: list[socket.socket] = []
    if config.presence_rp_id != "localhost":
        return held
    try:
        for address in (item for item in _LOOPBACK if item != config.bind_host):
            try:
                held.append(bind_listener(address, port))
            except OSError as exc:
                if exc.errno in {errno.EADDRINUSE, errno.EACCES}:
                    raise LaunchRefused("REMOTE_LOCALHOST_NAME_TAKEN") from exc
                # Anything else: this computer has no such loopback address, so no program can take it.
    except BaseException:
        for item in held:
            item.close()
        raise
    return held


class HttpsOnly:
    """Behind a TLS proxy: a browser that opens the private address itself gets neither the page nor an answer.

    The proxy sets ``X-Forwarded-Proto``; a browser never does. It keeps a person from typing the access code into a page
    that came over plain http. It is no protection against a program that writes the header itself.
    """

    def __init__(self, app: Any, origin: str) -> None:
        self.app, self.origin = app, origin

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and dict(scope["headers"]).get(b"x-forwarded-proto") != b"https":
            from starlette.responses import PlainTextResponse

            answer = PlainTextResponse(f"HTTPS_REQUIRED: open {self.origin}/ui/remote.html", status_code=403)
            await answer(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _guarded(app: Any, config: RemoteConfig) -> Any:
    https = [item for item in config.presence_origins if item.startswith("https://")]
    behind_proxy = https and classify_bind_address(config.bind_host) != "LOOPBACK"
    return HttpsOnly(app, https[0]) if behind_proxy else app


def _default_app() -> Any:
    from pados.remote.app import create_remote_app

    return create_remote_app()


def _default_server(app: Any) -> Any:
    import uvicorn

    # No host/port/fd/uds here: the server only ever serves the socket passed to run().
    return uvicorn.Server(uvicorn.Config(app, workers=1, proxy_headers=False, server_header=False,
                                         log_level="warning"))


def serve(*, port: int | None = None, app_factory: Callable[[], Any] = _default_app,
          server_factory: Callable[[Any], Any] = _default_server) -> int:
    from pados.config import get_settings
    from pados.operability.log_settings import server_log

    settings = get_settings()
    if not settings.remote_config:
        raise LaunchRefused("PADOS_REMOTE_CONFIG_REQUIRED")
    config = RemoteConfig.load(settings.remote_config)
    check = check_remote_deployment(settings, remote_bind_host=config.bind_host)
    if not check.ok:
        raise LaunchRefused(",".join(check.violations))
    if port is not None and port != config.port and config.presence_rp_id == "localhost":
        raise LaunchRefused("REMOTE_PORT_DIFFERS")
    port = config.port if port is None else port
    sock = bind_listener(config.bind_host, port)
    companions: list[socket.socket] = []
    try:
        companions = _loopback_companions(config, port)
        attest_listener(sock, bind_host=config.bind_host)
        with server_log("remote", settings):
            server_factory(_guarded(app_factory(), config)).run(sockets=[sock, *companions])
    finally:
        for item in (sock, *companions):
            item.close()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pados.remote.serve")
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)
    try:
        return serve(port=args.port)
    except LaunchRefused as exc:
        print(f"PADOS remote launch refused: {exc.code}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
