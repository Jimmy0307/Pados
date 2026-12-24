# SPDX-License-Identifier: AGPL-3.0-only
"""Live Operations E2E: the 維運 (Operations) routes and page against a real ``pados serve`` and PostgreSQL.

Reuses the product work-loop bootstrap unchanged (scripts/dogfood/product_flow_e2e.py) for a project with documents and
evidence. Then:

  1. health, logs, metrics and storage per project are measured, not assumed;
  2. sign-in records: a paired browser, a refused code and a revoked device are in PostgreSQL, without code or token.
     With a private cluster the database is then stopped: a revocation still works, waits on disk, and is stored later;
  3. cleanup: the paired browser sees a preview and is refused; the control token deletes exactly that preview once, and
     every evidence file is still there;
  4. backups made in the terminal, plain and encrypted: listed and checked over HTTP, a changed byte is found, and the
     encrypted one is restored into new databases and an empty directory;
  5. with ``--prometheus DIR``: the official Prometheus scrapes this server (scripts/release/observability_check.py);
  6. with ``--playwright``: web/e2e/operations-live.spec.ts, screenshots to ``--evidence``.

Evidence: ``<out>/OPERATIONS_E2E_RESULT.json`` (``pados.operations-e2e.v1``). Exit 0 only when no step FAILED. Loopback
only; never uses a port that is already taken. The passphrase is a throwaway made for the run.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - the demo flow (unchanged)

REPO = dogfood.REPO
CONTRACT = "pados.operations-e2e.v1"
OPERATIONS = "/control/operations"
SUFFIX = "opse2e"


def read(browser: identity.Browser, name: str) -> dict[str, Any]:
    reply = browser.send("GET", f"{OPERATIONS}/{name}")
    if reply.status != 200 or not isinstance(reply.body, dict):
        raise RuntimeError(f"GET {name}: {reply.status} {reply.text[:200]}")
    return reply.body


def expired(path: Path, content: bytes = b"synthetic") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    past = time.time() - 400 * 86400
    os.utime(path, (past, past))
    return path


def measured(ctx: identity.Context, browser: identity.Browser, project_name: str) -> None:
    health, summary, storage = read(browser, "health")["health"], read(browser, "summary"), read(browser, "storage")
    names = {check["name"]: check["status"] for check in health["checks"]}
    ctx.run.record("health_is_reported", health["kind"] == "readiness" and "learning_outcome_store" in names,
                   overall=health["status"], checks=names)
    logs = {row["component"]: row for row in summary["logs"]["components"]}
    ctx.run.record("the_server_log_is_bounded_and_counted", logs.get("api", {}).get("bytes", 0) > 0
                   and summary["logs"]["limit_per_component_bytes"] == summary["logs"]["max_bytes"] * summary["logs"]["max_files"],
                   logs=summary["logs"]["components"], metrics=summary["metrics"])
    row = next((item for item in storage["projects"] if item["name"] == project_name), {})
    ctx.run.record("storage_is_measured_per_project", (row.get("document_bytes") or 0) > 0 and (row.get("evidence_bytes") or 0) > 0
                   and row["used_bytes"] == row["document_bytes"] + row["evidence_bytes"] and row["state"] == "NO_BUDGET",
                   project=row, model_caches=storage["model_caches"])


def events_of(browser: identity.Browser, **filters: str) -> list[dict[str, Any]]:
    query = "&".join(f"{name}={value}" for name, value in filters.items())
    return list(read(browser, f"identity-audit?{query}")["events"])


def identity_audit(ctx: identity.Context, browser: identity.Browser) -> None:
    refused = ctx.pair(ctx.browser("Wrong code"), "AAAAA-AAAAA")
    other = ctx.browser("Second browser")
    ctx.pair(other, ctx.mint_code("device_pair_second", "Second browser"))
    revoked = browser.send("POST", f"/identity/v1/devices/{other.device_id}/revoke")
    page = read(browser, "identity-audit?limit=200")
    found = {(event["event_type"], event["outcome"]) for event in page["events"]}
    wanted = {("PAIRING_CODE_CREATED", "SUCCEEDED"), ("DEVICE_PAIRED", "SUCCEEDED"), ("SESSION_CREATED", "SUCCEEDED"),
              ("DEVICE_REVOKED", "SUCCEEDED")}
    text = json.dumps(page)
    leaks = [kind for kind, values in ctx.secrets_seen.items() for value in values if value in text]
    ctx.run.record("identity_events_are_stored_without_secrets", page["available"] and wanted <= found and not leaks
                   and refused.status == 403 and revoked.status == 200 and any(outcome == "REFUSED" for _, outcome in found),
                   events=sorted(f"{kind}:{outcome}" for kind, outcome in found), leaks=leaks)
    ctx.run.record("identity_events_are_filtered", [event["event_type"] for event in events_of(
        browser, event_type="DEVICE_REVOKED", subject=other.device_id)] == ["DEVICE_REVOKED"])


def start_again(cluster: dogfood.Cluster) -> None:
    """``Cluster.start`` also creates the cluster; this one exists."""
    subprocess.run([str(cluster._exe("pg_ctl")), "-D", str(cluster.data), "-l", str(cluster.log), "-w", "-o",
                    f"-p {cluster.port} -c listen_addresses=127.0.0.1", "start"], check=True, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)


def revoke_without_database(ctx: identity.Context, browser: identity.Browser, cluster: dogfood.Cluster | None) -> None:
    name = "revocation_works_while_the_database_is_down"
    if cluster is None:
        identity.note(ctx.run, name, "SKIPPED", reason="needs --pg-bin: a database server of its own")
        return
    other = ctx.browser("Third browser")
    ctx.pair(other, ctx.mint_code("device_pair_third", "Third browser"))
    cluster.stop()
    try:
        revoked = browser.send("POST", f"/identity/v1/devices/{other.device_id}/revoke")
        used = other.send("GET", f"{OPERATIONS}/summary")
        away = read(browser, "identity-audit")
    finally:
        start_again(cluster)
    stored: list[dict[str, Any]] = []
    for _ in range(30):
        page = read(browser, f"identity-audit?event_type=DEVICE_REVOKED&subject={other.device_id}")
        stored = page["events"]
        if stored:
            break
        time.sleep(1)
    ctx.run.record(name, revoked.status == 200 and used.status in {401, 403} and away["available"] is False
                   and away["waiting_bytes"] > 0 and len(stored) == 1,
                   revoke=revoked.status, revoked_browser=used.status, waiting_bytes=away["waiting_bytes"], stored=len(stored))


def cleanup(ctx: identity.Context, browser: identity.Browser) -> None:
    runtime = ctx.root / "runtime" / "local"
    logs = Path(read(browser, "summary")["logs"]["directory"].replace("$HOME", str(Path.home()), 1))
    old = [expired(runtime / "cache" / "old.bin"), expired(logs / "api-2024-01-01T00-00-00-000Z.err.log")]
    owners_file = expired(logs / "my-notes.txt")
    evidence = {path: path.stat().st_size for path in (runtime / "artifacts").rglob("*") if path.is_file()}
    plan = read(browser, "storage/cleanup")["plan"]
    body = {"plan_hash": plan["plan_hash"], "generated_at": plan["generated_at"]}
    denied = browser.send("POST", f"{OPERATIONS}/storage/cleanup", body)
    kept = all(path.exists() for path in old)
    changed, _ = ctx.token_api.call("POST", f"{OPERATIONS}/storage/cleanup", {**body, "plan_hash": "0" * 64})
    status, done = ctx.token_api.call("POST", f"{OPERATIONS}/storage/cleanup", body)
    again, _ = ctx.token_api.call("POST", f"{OPERATIONS}/storage/cleanup", body)
    same = {path: path.stat().st_size for path in (runtime / "artifacts").rglob("*") if path.is_file()} == evidence
    ctx.run.record("cleanup_deletes_only_the_confirmed_preview", plan["items"] == 2 and denied.status == 403 and kept
                   and changed == 409 and status == 200 and done["result"]["deleted"] == 2 and again == 409
                   and not any(path.exists() for path in old) and owners_file.exists() and bool(evidence) and same,
                   files=[item["name"] for item in plan["files"]], session=denied.status, changed_plan=changed, applied=status,
                   repeated=again, evidence_files=len(evidence))


def installer(ctx: identity.Context, name: str, *words: str) -> tuple[int, dict[str, Any]]:
    result = ctx.run.command(name, [sys.executable, "-m", "pados.install", *words], ctx.env, check=False)
    with contextlib.suppress(ValueError):
        return result.returncode, json.loads(result.stdout[result.stdout.index("{"):])
    return result.returncode, {}


@dataclass
class Server:
    """``pados serve`` of this run. A backup is only made while it is stopped."""

    run: dogfood.Run
    env: dict[str, str]
    port: int
    process: Any = None
    starts: int = 0

    def start(self) -> None:
        self.starts += 1
        self.process = dogfood.start_server(self.run, self.env, self.port, f"serve_operations_{self.starts}")

    def stop(self) -> None:
        if self.process is not None:
            dogfood.stop_server(self.process)
            self.process = None


def backups(ctx: identity.Context, browser: identity.Browser, pg_bin: Path | None, server: Server) -> None:
    folder, common = Path(ctx.env["PADOS_BACKUP_ROOT"]), ["--from-environment"]
    if pg_bin:
        common += ["--pg-bin", str(pg_bin)]
    folder.mkdir(parents=True, exist_ok=True)
    key = ctx.root / "passphrase.txt"
    key.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    ctx.remember("control", key.read_text(encoding="utf-8"))  # the leak scan then looks for it as well
    home = ["--home", str(ctx.root / "home")]
    refused, answer = installer(ctx, "backup_while_running", "backup", *home, "--to", str(folder / "refused"), *common)
    ctx.run.record("no_backup_while_pados_runs", refused != 0 and answer.get("code") == "SERVICES_RUNNING"
                   and not (folder / "refused").exists(), exit=refused, code=answer.get("code"))
    server.stop()
    plain, _ = installer(ctx, "backup_plain", "backup", *home, "--to", str(folder / "plain"), *common)
    sealed, _ = installer(ctx, "backup_encrypted", "backup", *home, "--to", str(folder / "sealed.padosbak"), "--encrypt",
                          "--passphrase-file", str(key), *common)
    server.start()
    listed = {row["name"]: row["kind"] for row in read(browser, "backups")["listing"]["sets"]}
    checks = {name: browser.send("POST", f"{OPERATIONS}/backups/{name}/verify") for name in listed}
    ctx.run.record("backups_are_listed_and_checked", (plain, sealed) == (0, 0)
                   and listed == {"plain": "PLAIN", "sealed.padosbak": "ENCRYPTED"}
                   and all(reply.status == 200 for reply in checks.values()),
                   listed=listed, checks={name: reply.body for name, reply in checks.items()})
    _damaged(ctx, browser, folder)
    code, result = installer(ctx, "restore_encrypted", "restore", *home, "--from", str(folder / "sealed.padosbak"), "--suffix",
                             SUFFIX, "--files-to", str(ctx.root / "restored"), "--passphrase-file", str(key), *common)
    files = sum(1 for path in (ctx.root / "restored").rglob("*") if path.is_file())
    ctx.run.record("the_encrypted_backup_restores_beside_the_original", code == 0 and files > 0, exit=code, files=files,
                   status=result.get("status"))
    key.unlink()


def _damaged(ctx: identity.Context, browser: identity.Browser, folder: Path) -> None:
    copy = folder / "changed"
    shutil.copytree(folder / "plain", copy)
    victim = max((path for path in copy.rglob("*") if path.is_file() and path.name != "manifest.json"),
                 key=lambda path: path.stat().st_size)
    content = bytearray(victim.read_bytes())
    content[len(content) // 2] ^= 1
    victim.write_bytes(bytes(content))
    reply = browser.send("POST", f"{OPERATIONS}/backups/changed/verify")
    shutil.rmtree(copy)
    ctx.run.record("a_changed_backup_is_refused", reply.status == 409, http=reply.status, code=reply.code)


def prometheus(ctx: identity.Context, directory: Path | None) -> None:
    if directory is None:
        identity.note(ctx.run, "prometheus_scrapes_this_server", "SKIPPED", reason="run without --prometheus")
        return
    result = ctx.run.command("prometheus", [sys.executable, "scripts/release/observability_check.py", str(directory.resolve()),
                                            "--metrics-url", f"http://127.0.0.1:{ctx.api_port}/metrics"], ctx.env, check=False)
    ctx.run.record("prometheus_scrapes_this_server", result.returncode == 0, exit=result.returncode)


def playwright_live(ctx: identity.Context, args: argparse.Namespace) -> None:
    run, name = ctx.run, "playwright_operations_live"
    if identity.port_busy(args.web_port):
        run.record(name, False, reason=f"web port {args.web_port} is already in use")
        return
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    api = f"http://127.0.0.1:{ctx.api_port}"
    env = {k: v for k, v in os.environ.items() if not k.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": api, "PADOS_E2E_OPERATIONS_LIVE": "1",
                "PADOS_E2E_PYTHON": sys.executable, "PADOS_E2E_API_URL": api, "PADOS_E2E_EVIDENCE_DIR": str(evidence),
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"), "PYTHONUTF8": "1"})
    argv = ["npx", "playwright", "test", "e2e/operations-live.spec.ts", "--reporter=list", "--workers=1",
            "--output", str(run.out / "playwright-results")]
    result = subprocess.run(argv, cwd=REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=1800, shell=os.name == "nt")
    (run.out / f"{name}.log").write_text(f"exit={result.returncode}\n{result.stdout}\n--- stderr\n{result.stderr}", encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    shots = sorted(path.name for path in evidence.glob("*.png"))
    run.record(name, result.returncode == 0 and any("passed" in line for line in summary)
               and not any("failed" in line or "skipped" in line for line in summary) and bool(shots),
               exit=result.returncode, summary=summary, screenshots=shots)


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str],
             cluster: dogfood.Cluster | None) -> None:
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = Server(run, env, args.api_port)
    try:
        server.start()
        browser = ctx.browser("Operations E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Operations E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        project_name = f"維運示範 {int(time.time())}"
        product.flow(ctx, browser, project_name)
        measured(ctx, browser, project_name)
        identity_audit(ctx, browser)
        cleanup(ctx, browser)
        backups(ctx, browser, args.pg_bin, server)
        prometheus(ctx, args.prometheus)
        if args.playwright:
            expired(root / "runtime" / "local" / "cache" / "old-again.bin")
            playwright_live(ctx, args)
        else:
            identity.note(run, "playwright_operations_live", "SKIPPED", reason="run without --playwright")
        revoke_without_database(ctx, browser, cluster)
    finally:
        server.stop()
    product.leak_scan(ctx)


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, help="screenshot directory for --playwright (default: <out>/shots)")
    parser.add_argument("--pg-bin", type=Path, help="native PostgreSQL bin dir: start a private loopback cluster")
    parser.add_argument("--pg-host", default="127.0.0.1")
    parser.add_argument("--pg-port", type=int, default=55482)
    parser.add_argument("--pg-user", default="pados")
    parser.add_argument("--api-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--web-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--prometheus", type=Path, help="directory of an unpacked official Prometheus release")
    parser.add_argument("--playwright", action="store_true", help="also run web/e2e/operations-live.spec.ts")
    args = parser.parse_args(argv)
    args.api_port, args.web_port = args.api_port or identity.free_port(), args.web_port or identity.free_port()
    args.evidence = args.evidence or args.out / "shots"
    return args


def report(args: argparse.Namespace, run: dogfood.Run, started: float) -> bool:
    passed = not any(step["status"] == "FAIL" for step in run.steps)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    counts = {status: sum(1 for s in run.steps if s["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    target = run.out / "OPERATIONS_E2E_RESULT.json"
    target.write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": head,
        "platform": platform.platform(), "python": sys.version.split()[0], "seconds": int(time.time() - started),
        "finished": datetime.now(UTC).isoformat(), "counts": counts,
        "options": {"playwright": args.playwright, "prometheus": args.prometheus is not None,
                    "pg_mode": "private-cluster" if args.pg_bin else "existing-server"},
        "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    print(f"OPERATIONS E2E {'PASS' if passed else 'FAIL'} {counts} -> {target}", flush=True)
    return passed


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-operations-e2e-"))
    db_pass = "" if args.pg_bin else os.environ.get("PADOS_DB_PASSWORD", "")
    cluster = dogfood.Cluster(args.pg_bin, root, args.pg_port) if args.pg_bin else None
    started = time.time()
    try:
        for name, port in (("api", args.api_port), ("web", args.web_port), ("postgres", args.pg_port if cluster else 0)):
            if port and identity.port_busy(port):
                raise RuntimeError(f"{name} port {port} is already in use")
        if cluster:
            cluster.start()
        run.record("postgres_ready", True, mode="private-cluster" if cluster else "existing-server", port=args.pg_port)
        env = identity.prepare(args, run, root, db_pass)
        (root / "tmp").mkdir()  # the cleanup looks for restore leftovers in the temporary directory: never the real one
        env.update({"PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS": "3600", "PADOS_BACKUP_ROOT": str(root / "backups"),
                    **dict.fromkeys(("TMP", "TEMP", "TMPDIR"), str(root / "tmp"))})
        exercise(args, run, root, env, cluster)
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("unexpected_failure", False, error=f"{type(exc).__name__}: {exc}"[:800])
    finally:
        if cluster:
            cluster.stop()
        with contextlib.suppress(OSError):
            shutil.rmtree(root, ignore_errors=True)
    return 0 if report(args, run, started) else 1


if __name__ == "__main__":
    raise SystemExit(main())
