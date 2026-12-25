# SPDX-License-Identifier: AGPL-3.0-only
"""Live local-model summary E2E: 摘要 in the Control Center, from a real measurement to a draft for the person.

Real ``pados serve``, PostgreSQL, browser and Ollama model. Needs an M3 report measured on this computer with the
runtime version that runs now (docs/product/DOGFOOD_AI_ENABLEMENT_zh-TW.md, step 2):

  1. ``pados model register`` records the measurement; the project still has no usable model;
  2. ``pados model authorize`` refuses piped input: only a person at a terminal authorizes. The harness then authorizes
     ONE synthetic project directly in this disposable runtime. That is a test fixture, never an owner's authorization;
  3. with ``--playwright``: web/e2e/local-summary-live.spec.ts asks for a summary, approves the plan and reads the draft;
  4. the job carries the measured execution; the draft cannot become an accepted result; revoking ends the access.

Evidence: ``<out>/LOCAL_SUMMARY_E2E_RESULT.json``. Exit 0 only when no step FAILED. Loopback only.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)

REPO = dogfood.REPO
CONTRACT = "pados.local-summary-e2e.v1"


def cli(env: dict[str, str], *arguments: str, typed: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "pados.cli.main", "model", *arguments], cwd=dogfood.WORK, env=env, input=typed,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def local_worker(api: product.Product, project_id: str) -> tuple[str, str]:
    _, answer = api.call("GET", f"/control/workers?project_id={project_id}")
    worker = next(item for item in answer["workers"] if item["worker_id"] == "ollama-local")
    return worker["availability"], worker["reason"]


def new_project(api: product.Product, name: str) -> str:
    _, created = api.call("POST", "/control/projects", {"name": name, "description": "synthetic",
                                                        "idempotency_key": product.key("web-project")})
    return str(created["project"]["id"])


def authorize_fixture(env: dict[str, str], model_ref: str, project_id: str) -> None:
    from pados.cli.model import authorize_model
    from pados.config import Settings

    authorize_model(Settings(_env_file=None, **{key: value for key, value in env.items() if key in {
        "PADOS_MODEL_CATALOG", "PADOS_COMPUTE_NODES_CONFIG", "PADOS_PROVIDERS_SETUP"}}), model_ref, (project_id,))


def playwright_live(ctx: identity.Context, args: argparse.Namespace, project_name: str) -> None:
    run = ctx.run
    args.evidence.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_SUMMARY_LIVE": "1", "PADOS_E2E_PYTHON": sys.executable,
                "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"),
                "PADOS_E2E_PROJECT_NAME": project_name, "PADOS_E2E_EVIDENCE_DIR": str(args.evidence), "PYTHONUTF8": "1"})
    argv = ["npx", "playwright", "test", "e2e/local-summary-live.spec.ts", "--reporter=list", "--workers=1",
            "--output", str(run.out / "playwright-results")]
    result = subprocess.run(argv, cwd=REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=900, shell=os.name == "nt")
    (run.out / "playwright_local_summary_live.log").write_text(
        f"exit={result.returncode}\n--- stdout\n{result.stdout}\n--- stderr\n{result.stderr}", encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    run.record("playwright_local_summary_live", result.returncode == 0 and any("passed" in s for s in summary)
               and not any("failed" in s or "skipped" in s for s in summary), exit=result.returncode, summary=summary)


def draft_stays_a_draft(run: dogfood.Run, api: product.Product, project_id: str, profile_id: str) -> None:
    _, work = api.call("GET", f"/control/projects/{project_id}/work")
    loop = work["loops"][0]
    _, iterations = api.call("GET", f"/control/loops/{loop['id']}/iterations")
    _, job = api.call("GET", f"/control/jobs/{iterations['iterations'][-1]['job_id']}")
    usage: Any = job["job"]["usage_metadata"]
    measured = (json.loads(usage) if isinstance(usage, str) else usage)["measured_execution"]
    run.record("the_draft_came_from_the_measured_model", measured["profile_id"] == profile_id
               and job["job"]["worker_id"] == "ollama-local" and loop["status"] == "COMPLETED", measured=measured)
    status, answer = api.call("POST", f"/control/loops/{loop['id']}/result-candidate", {})
    _, work = api.call("GET", f"/control/projects/{project_id}/work")
    run.record("a_model_draft_cannot_be_accepted", not any(item.get("approval_id") for item in work["candidates"]),
               http=status, answer=answer, candidates=work["candidates"])


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    profile = json.loads(args.profile.read_text(encoding="utf-8"))["profile"]
    tag = profile["artifact"]["artifact_ref"]
    model_ref = f"{profile['artifact']['runtime_family']}/{tag}@{profile['artifact']['manifest_digest']}"
    env.update({"PADOS_MODEL_CATALOG": str(root / "runtime" / "local" / "model-catalog.json"),
                "PADOS_COMPUTE_NODES_CONFIG": str(root / "runtime" / "local" / "compute-nodes.json"),
                "PADOS_CHAT_PROVIDER": "ollama", "PADOS_CHAT_MODEL": tag, "PADOS_LOCAL_INFERENCE_TIMEOUT_SECONDS": "120"})
    registered = cli(env, "register", str(args.profile.resolve()), "--profile-id", profile["profile_id"])
    run.record("measurement_registered", registered.returncode == 0, exit=registered.returncode, output=registered.stdout[-600:],
               error=registered.stderr[-300:])
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_summary")
    try:
        browser = ctx.browser("Local summary E2E")
        run.record("browser_paired", ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Local summary E2E")).status == 200)
        api = product.Product(identity.SessionApi(browser))
        name = f"摘要示範 {int(time.time())}"
        project_id, other = new_project(api, name), new_project(api, f"{name} B")
        before = local_worker(api, project_id)
        run.record("registered_is_not_authorized", before[0] != "AVAILABLE", worker=before)
        piped = cli(env, "authorize", model_ref, "--project", project_id, typed=profile["profile_id"][4:12] + "\n")
        run.record("a_program_cannot_authorize", piped.returncode == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in piped.stderr
                   and local_worker(api, project_id)[0] != "AVAILABLE", exit=piped.returncode, error=piped.stderr[-200:])
        authorize_fixture(env, model_ref, project_id)
        after, elsewhere = local_worker(api, project_id), local_worker(api, other)
        run.record("authorization_reaches_one_project_only", after[0] == "AVAILABLE" and elsewhere[0] != "AVAILABLE",
                   project=after, other=elsewhere, by="TEST_FIXTURE_IN_DISPOSABLE_RUNTIME")
        if args.playwright:
            playwright_live(ctx, args, name)
            draft_stays_a_draft(run, api, project_id, profile["profile_id"])
        else:
            identity.note(run, "playwright_local_summary_live", "SKIPPED", reason="run without --playwright")
        revoked = cli(env, "revoke", model_ref)
        gone = local_worker(api, project_id)
        run.record("revoking_ends_the_access", revoked.returncode == 0 and gone[0] != "AVAILABLE", worker=gone)
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True, help="M3_MODEL_CAPABILITY_PROFILE.json of this computer")
    parser.add_argument("--evidence", type=Path, help="screenshot directory (default: <out>/shots)")
    parser.add_argument("--pg-bin", type=Path, required=True, help="PostgreSQL bin dir: start a private loopback cluster")
    parser.add_argument("--pg-host", default="127.0.0.1")
    parser.add_argument("--pg-port", type=int, default=55482)
    parser.add_argument("--pg-user", default="pados")
    parser.add_argument("--api-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--web-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--playwright", action="store_true", help="also run web/e2e/local-summary-live.spec.ts")
    args = parser.parse_args(argv)
    args.api_port = args.api_port or identity.free_port()
    args.web_port = args.web_port or identity.free_port()
    run = dogfood.Run(args.out.resolve())
    args.evidence = (args.evidence or run.out / "shots").resolve()
    root = Path(tempfile.mkdtemp(prefix="pados-summary-e2e-"))
    cluster = dogfood.Cluster(args.pg_bin, root, args.pg_port)
    started = time.time()
    try:
        cluster.start()
        exercise(args, run, root, identity.prepare(args, run, root, ""))
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("unexpected_failure", False, error=f"{type(exc).__name__}: {exc}"[:800])
    finally:
        cluster.stop()
        with contextlib.suppress(OSError):
            shutil.rmtree(root, ignore_errors=True)
    passed = not any(step["status"] == "FAIL" for step in run.steps)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    counts = {status: sum(1 for s in run.steps if s["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    (run.out / "LOCAL_SUMMARY_E2E_RESULT.json").write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": head,
        "platform": platform.platform(), "seconds": int(time.time() - started),
        "finished": datetime.now(UTC).isoformat(), "counts": counts, "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    print(f"LOCAL SUMMARY E2E {'PASS' if passed else 'FAIL'} {counts}", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
