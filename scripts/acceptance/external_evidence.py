# SPDX-License-Identifier: AGPL-3.0-only
"""The evidence file of external_acceptance.py: checks, the result they give, and the calls to the running PADOS.

A result is LIVE_PASS only when every check passed AND nothing in the way was a stand-in for the real service.
Evidence holds codes, counts and host names. It never holds a token, a private path, a full tenant id, a question, a
document name or the text of an answer.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import httpx

from pados import __version__
from pados.config import Settings
from pados.control.security import CONTROL_TOKEN_HEADER
from pados.external_integrations.stand_in import Resolver, addresses, stand_in

ROOT: Final = Path(__file__).resolve().parents[2]
SCHEMA: Final = "pados.external-acceptance.v1"
PASS, FAIL = "PASS", "FAIL"
LIVE_PASS, SIMULATED_PASS, NOT_CONFIGURED = "LIVE_PASS", "SIMULATED_PASS", "NOT_CONFIGURED"
EXIT_CODES: Final[Mapping[str, int]] = {LIVE_PASS: 0, FAIL: 1, NOT_CONFIGURED: 3, SIMULATED_PASS: 4}
STAND_IN_TRANSPORT: Final = "STAND_IN_TEST_TRANSPORT"
_CODE: Final = re.compile(r"[A-Z][A-Z0-9_]{3,95}")
CALL_SECONDS: Final = 180.0  # a chat probe may wait for the gateway's own read timeout


class NotConfigured(Exception):
    """Something the owner must set up first. ``codes`` name it."""

    def __init__(self, *codes: str) -> None:
        super().__init__(", ".join(codes))
        self.codes = codes


class Refused(Exception):
    """The run cannot go on; ``code`` is recorded as a failed check."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    code: str | None = None
    detail: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Finding:
    """What one subcommand found. ``stand_ins`` holds a code for every part that was not the real service."""

    checks: tuple[Check, ...]
    stand_ins: tuple[str, ...] = ()
    target: Mapping[str, Any] = field(default_factory=dict)
    statements: Mapping[str, str] = field(default_factory=dict)
    limits: tuple[str, ...] = ()


def check(name: str, passed: bool, code: str, **detail: Any) -> Check:
    return Check(name, PASS if passed else FAIL, None if passed else code, detail)


def result_of(finding: Finding) -> str:
    if not finding.checks or any(item.status != PASS for item in finding.checks):
        return FAIL
    return SIMULATED_PASS if finding.stand_ins else LIVE_PASS


@dataclass(frozen=True)
class Context:
    """What a subcommand works with. Tests replace the outside parts; a replaced transport is always a stand-in."""

    settings: Settings
    api: httpx.Client
    token: Callable[[], str]
    provider_transport: httpx.BaseTransport | None = None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    sleep: Callable[[float], None] = time.sleep
    say: Callable[[str], None] = print
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    resolve: Resolver = addresses

    def call(self, method: str, path: str, body: dict[str, Any] | None = None,
             params: dict[str, str] | None = None) -> dict[str, Any]:
        """One call to the running PADOS on this computer. The token goes only into the header."""
        try:
            answer = self.api.request(method, path, headers={CONTROL_TOKEN_HEADER: self.token()}, json=body,
                                      params=params)
            document = answer.json()
        except httpx.HTTPError:
            raise Refused("PADOS_NOT_REACHABLE") from None
        except ValueError:
            raise Refused("PADOS_ANSWER_UNREADABLE") from None
        if answer.status_code >= 400 or not isinstance(document, dict):
            raise Refused(_refusal(document, answer.status_code))
        return document

    def stand_ins(self, urls: Iterable[str]) -> tuple[str, ...]:
        found = {code for url in urls if (code := stand_in(url, resolve=self.resolve))}
        return tuple(sorted(found))

    def wait_for(self, seconds: float, look: Callable[[], Any]) -> Any:
        """What ``look`` returns as soon as it is not ``None``; ``None`` when the time is over."""
        end = self.clock().timestamp() + seconds
        while (found := look()) is None and self.clock().timestamp() < end:
            self.sleep(2.0)
        return found


def _refusal(document: Any, status: int) -> str:
    """The closed code of a refusal (``error.code`` or FastAPI's ``detail``); any other text is left out."""
    parts = document if isinstance(document, dict) else {}
    error = parts.get("error")
    found = (error.get("code") if isinstance(error, dict) else None, parts.get("detail"))
    return next((code for code in found if isinstance(code, str) and _CODE.fullmatch(code)), f"HTTP_{status}")


def _git(*words: str) -> str:
    try:
        return subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
    except OSError:
        return ""


def versions() -> dict[str, Any]:
    head = _git("rev-parse", "HEAD")
    return {"commit": head or None, "uncommitted_changes": bool(_git("status", "--porcelain")) if head else None,
            "runtime_version": __version__}


def server_version(context: Context) -> Check:
    """The running PADOS must be this version, or the evidence would describe another one."""
    found = str(context.call("GET", "/health").get("version"))[:40]
    return check("running_pados_is_this_version", found == __version__, "PADOS_VERSION_DIFFERS", server_version=found)


def evidence(integration: str, started: datetime, finished: datetime, finding: Finding | None,
             missing: tuple[str, ...] = ()) -> dict[str, Any]:
    body: dict[str, Any] = {"schema": SCHEMA, "integration": integration, **versions(),
                            "started_at": started.isoformat(), "finished_at": finished.isoformat()}
    if finding is None:
        return {**body, "result": NOT_CONFIGURED, "missing": list(missing), "checks": []}
    return {**body, "result": result_of(finding), "stand_ins": list(finding.stand_ins), "target": dict(finding.target),
            "statements": dict(finding.statements), "limits": list(finding.limits), "missing": [],
            "checks": [{"name": item.name, "status": item.status, "code": item.code, "detail": dict(item.detail)}
                       for item in finding.checks]}
