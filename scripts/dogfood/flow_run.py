# SPDX-License-Identifier: AGPL-3.0-only
"""The frame of a live flow: a private PostgreSQL, data of its own, one paired browser session, and the result file."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import identity_e2e as identity  # shared helpers
import local_dogfood_e2e as dogfood  # shared helpers

Exercise = Callable[[argparse.Namespace, identity.Context], None]


def parser(description: str) -> argparse.ArgumentParser:
    found = argparse.ArgumentParser(description=description)
    found.add_argument("--out", type=Path, required=True)
    found.add_argument("--pg-bin", type=Path, required=True, help="PostgreSQL bin dir: start a private loopback cluster")
    found.add_argument("--pg-port", type=int, default=0)
    found.add_argument("--playwright", action="store_true", help="also do the part of the page in a real browser")
    return found


def page(args: argparse.Namespace, ctx: identity.Context, spec: str, step: str, **values: str) -> None:
    """One live spec in a real browser. Its name becomes the step."""
    if not args.playwright:
        identity.note(ctx.run, step, "SKIPPED", reason="run without --playwright")
        return
    shots = ctx.run.out / "shots"
    shots.mkdir(exist_ok=True)
    env = {key: value for key, value in os.environ.items() if not key.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}", "PADOS_E2E_FLOW_LIVE": "1",
                "PADOS_E2E_PAIRING_CODE": ctx.mint_code(f"device_pair_{step}", "Playwright"), "PADOS_E2E_EVIDENCE_DIR": str(shots), **values})
    done = subprocess.run(["npx", "playwright", "test", f"e2e/{spec}", "--reporter=list", "--workers=1", "--output",
                           str(ctx.run.out / "playwright-results")], cwd=dogfood.REPO / "web", env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=900, shell=os.name == "nt")
    (ctx.run.out / f"{step}.log").write_text(f"exit={done.returncode}\n{done.stdout}\n{done.stderr}", encoding="utf-8")
    ended = [line.strip() for line in done.stdout.splitlines() if line.strip().endswith(")") and ("passed" in line or "failed" in line)]
    ctx.run.record(step, done.returncode == 0 and any("passed" in line for line in ended) and " skipped" not in done.stdout,
                   exit=done.returncode, summary=ended[-2:])


def main(args: argparse.Namespace, name: str, exercise: Exercise, settings: Callable[[Path], Mapping[str, str]]) -> int:
    """``settings`` gives what the server needs beyond the usual, from the folder of this run."""
    args.pg_host, args.pg_user = "127.0.0.1", "pados"
    args.pg_port, args.api_port, args.web_port = args.pg_port or identity.free_port(), identity.free_port(), identity.free_port()
    run, root, started = dogfood.Run(args.out.resolve()), Path(tempfile.mkdtemp(prefix=f"pados-{name}-e2e-")), time.time()
    cluster = dogfood.Cluster(args.pg_bin, root, args.pg_port)
    try:
        cluster.start()
        env = identity.prepare(args, run, root, "")
        own = {} if dogfood.INSTALLED and dogfood.INSTALLED.shared else {"PADOS_HOME": str(root / "home")}
        env.update({**own, "PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS": "3600", **settings(root)})
        control = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
        ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port, f"http://127.0.0.1:{args.web_port}", control)
        ctx.remember("control", control)
        exercise(args, ctx)
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("unexpected_failure", False, error=f"{type(exc).__name__}: {exc}"[:800])
    finally:
        cluster.stop()
        with contextlib.suppress(OSError):
            shutil.rmtree(root, ignore_errors=True)
    counts = {status: sum(step["status"] == status for step in run.steps) for status in ("PASS", "FAIL", "SKIPPED")}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=dogfood.REPO, capture_output=True, text=True).stdout.strip()
    (run.out / f"{name.upper()}_E2E_RESULT.json").write_text(json.dumps({
        "runner_contract": f"pados.{name}-e2e.v1", "verdict": "FAIL" if counts["FAIL"] else "PASS", "commit": head,
        "platform": platform.platform(), "seconds": int(time.time() - started), "counts": counts, "steps": run.steps},
        indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"{name.upper()} E2E {counts}", flush=True)
    return 1 if counts["FAIL"] else 0


def paired(ctx: identity.Context, label: str) -> identity.Browser:
    browser = ctx.browser(label)
    ctx.run.record("browser_paired", ctx.pair(browser, ctx.mint_code("device_pair_cli_json", label)).status == 200)
    return browser


def own_settings(env: Mapping[str, str]) -> Any:
    """The settings that a command of this run's installation reads, for the fixtures that stand in for a person at the terminal."""
    from pados.config import Settings

    return Settings(_env_file=None, **{key: value for key, value in env.items() if key.startswith("PADOS_")})
