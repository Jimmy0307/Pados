# SPDX-License-Identifier: AGPL-3.0-only
"""Live E2E of runs that go on without a page: approve, close the browser, restart the server, find the result.

Reuses the bootstrap of work_management_e2e.py (``pados init``, lane migrations, identity sessions, browser pairing)
with the server's step driver ON. This script never calls a loop's step route.

  1. a goal with several check tasks is approved and started; the server is stopped while the run is open, started again,
     and the run finishes by itself; the audit shows one start, and one iteration for each step
  2. a spreadsheet is imported, turned into CSV by an approved request, and the file is read back with its digest
  3. a request that is approved but not started survives a restart, is in the recovery list, and starts from its id
  4. a goal is closed by the person only after the open work was confirmed
  5. with ``--playwright``: web/e2e/background-run-live.spec.ts approves an 8D request and closes the browser at once;
     after the restart a new browser finds the finished report

Evidence: ``<out>/BACKGROUND_RUN_E2E_RESULT.json``. Exit 0 only when no step FAILED. Loopback only.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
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
import knowledge_e2e as knowledge  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as work_e2e  # noqa: E402 - shared helpers (unchanged)

CONTRACT = "pados.background-run-e2e.v1"
SPEC = "e2e/background-run-live.spec.ts"
TASKS = 12
FACTS = [{"section": f"D{number}", "fact": f"Recorded fact {number}", "kind": "OBSERVATION"} for number in range(1, 9)]


def wait_for(read: Any, seconds: float = 180) -> str:
    """Looks (never steps) until the run has stopped."""
    deadline, status = time.monotonic() + seconds, ""
    while time.monotonic() < deadline:
        status = str(read())
        if status in product.STOPPED:
            return status
        time.sleep(0.5)
    return f"STILL_{status}"


class Requests:
    """Single work requests of one project, by id only."""

    def __init__(self, work: work_e2e.Work) -> None:
        self.work, self.root = work, f"/control/projects/{work.project_id}/work-requests"

    def ask(self, title: str, kind: str, inputs: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        status, reply = self.work.call("POST", self.root, {"title": title, "text": "", "work_kind": kind, "inputs": inputs,
                                                           "idempotency_key": product.key("web-work")})
        return status, reply.get("run") or reply

    def run(self, request_id: str) -> dict[str, Any]:
        return dict(self.work.call("GET", f"/control/work-requests/{request_id}/run")[1]["run"])

    def start(self, request_id: str) -> tuple[int, Any]:
        return self.work.call("POST", f"/control/work-requests/{request_id}/start", {})

    def approve(self, asked: dict[str, Any]) -> int:
        approval = asked["approval"]
        return self.work.call("POST", f"/control/approvals/{approval['id']}/approve", {
            "version": approval["version"], "idempotency_key": product.key("web-approve"), "reason": ""})[0]

    def outputs(self, request_id: str) -> list[dict[str, Any]]:
        loop = self.run(request_id)["loop_id"]
        jobs = [row["job_id"] for row in self.work.call("GET", f"/control/loops/{loop}/iterations")[1]["iterations"]]
        return [{**item, "job_id": job} for job in jobs if job
                for item in self.work.call("GET", f"/control/jobs/{job}/outputs")[1]["outputs"]]


def loop_status(work: work_e2e.Work, loop_id: str) -> str:
    return str(work.call("GET", f"/control/loops/{loop_id}")[1]["loop"]["status"])


def goal_run_survives(ctx: identity.Context, work: work_e2e.Work, server: subprocess.Popen[str]) -> subprocess.Popen[str]:
    run = ctx.run
    work.create("使用手冊每一章都檢查過")
    for number in range(TASKS):
        work.add(f"檢查第 {number + 1} 章")
    work.post("confirm", {"expected_hash": work.page["goal"]["content_hash"]})
    submitted, approved = work.submit(), work.approve()
    started = work.post(f"plans/{work.plan()['id']}/start")
    loop_id = str(work.plan()["loop_id"])
    dogfood.stop_server(server)
    server = dogfood.start_server(run, ctx.env, ctx.api_port, "serve_background_restarted")
    after = loop_status(work, loop_id)
    status = wait_for(lambda: loop_status(work, loop_id))
    events = [str(item["event_type"]) for item in work.call("GET", f"/control/loops/{loop_id}/events")[1]["events"]]
    rows = work.call("GET", f"/control/loops/{loop_id}/iterations")[1]["iterations"]
    run.record("a_started_run_finishes_after_a_server_restart", submitted == (200, None) and approved == 200
               and started == (200, None) and after == "RUNNING" and status == "COMPLETED"
               and events.count("LOOP_STARTED") == 1 and len(rows) == TASKS, right_after_restart=after, status=status,
               iterations=len(rows), starts=events.count("LOOP_STARTED"))
    return server


def goal_is_closed_by_a_person(run: dogfood.Run, work: work_e2e.Work) -> None:
    page = work.read()
    still = page["goal"]["status"]
    work.add("寫一份摘要給同事")
    body = {"expected_hash": work.page["goal"]["content_hash"], "outcome": "PARTIALLY_ACHIEVED", "note": "其餘下次再做"}
    unseen = work.post("achieve", body)
    closed = work.post("achieve", {**body, "open_work_seen": True})
    run.record("only_the_person_closes_a_goal", still == "ACTIVE" and page["progress"]["tasks_done"] == TASKS
               and unseen == (409, "GOAL_HAS_OPEN_WORK") and closed == (200, None)
               and work.page["goal"]["status"] == "PARTIALLY_ACHIEVED", before=still, unseen=unseen, closed=closed)


def spreadsheet_to_csv(ctx: identity.Context, browser: identity.Browser, work: work_e2e.Work) -> None:
    source = knowledge.Knowledge(ctx, browser, work.project_id)
    data = knowledge.documents()["table.xlsx"][0]
    job = source.finished(source.upload("table.xlsx", data))
    documents = source.call("GET", "/documents")[1]["documents"]
    requests = Requests(work)
    given = {"document": [{"document_id": documents[0]["id"], "version": 1}]} if documents else {}
    http, asked = requests.ask("表格轉成 CSV", "SPREADSHEET_TO_CSV", given)
    early, _ = requests.start(asked["id"]) if http == 200 else (0, None)
    approved = requests.approve(asked)
    started, reply = requests.start(asked["id"])
    status = wait_for(lambda: requests.run(asked["id"])["loop_status"])
    files = requests.outputs(asked["id"])
    texts = {item["name"]: browser.send("GET", f"/control/jobs/{item['job_id']}/outputs/{item['name']}").text for item in files}
    digests = {name: hashlib.sha256(text.encode("utf-8")).hexdigest() for name, text in texts.items()}
    ctx.run.record("a_spreadsheet_becomes_csv_with_evidence", job["status"] == "SUCCEEDED" and http == 200 and early == 409
                   and approved == 200 and started == 200 and status == "COMPLETED" and "otterscell" in texts.get("table.csv", "")
                   and "last saved" in texts.get("notes.txt", "")  # the sheet has a formula
                   and {item["name"]: item["sha256"] for item in files} == digests and len(digests) == 2, job=job["status"], early=early, status=status,
                   files=files, digests_of_answers=digests, reply=str(reply)[:200])


def approved_request_is_found_again(ctx: identity.Context, work: work_e2e.Work,
                                    server: subprocess.Popen[str]) -> subprocess.Popen[str]:
    requests = Requests(work)
    _, asked = requests.ask("刮痕 8D", "EIGHT_D_REPORT", {"facts": FACTS, "language": "zh"})
    approved = requests.approve(asked)
    dogfood.stop_server(server)
    server = dogfood.start_server(ctx.run, ctx.env, ctx.api_port, "serve_background_third")
    found = [(item["code"], item["request_id"]) for item in work.items("recovery")]
    state = requests.run(asked["id"])["state"]
    started, _ = requests.start(asked["id"])
    again, second = requests.start(asked["id"])
    status = wait_for(lambda: requests.run(asked["id"])["loop_status"])
    names = sorted(item["name"] for item in requests.outputs(asked["id"]))
    candidate, _ = work.call("POST", f"/control/loops/{requests.run(asked['id'])['loop_id']}/result-candidate", {})
    ctx.run.record("an_approved_request_starts_from_its_id", approved == 200 and state == "APPROVED"
                   and found == [("APPROVED_NOT_STARTED", asked["id"])] and started == again == 200
                   and second["run"]["loop_id"] == requests.run(asked["id"])["loop_id"] and status == "COMPLETED"
                   and names == ["8d-report.json", "8d-report.md"] and candidate == 200, recovery=found, state=state,
                   status=status, files=names, candidate_http=candidate)
    return server


def playwright_part(ctx: identity.Context, args: argparse.Namespace, part: str, project_name: str) -> None:
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_BACKGROUND_LIVE": part, "PADOS_E2E_PYTHON": sys.executable,
                "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"),
                "PADOS_E2E_PROJECT_NAME": project_name, "PADOS_E2E_EVIDENCE_DIR": str(evidence), "PYTHONUTF8": "1"})
    argv = ["npx", "playwright", "test", SPEC, "-g", part, "--reporter=list", "--workers=1", "--output",
            str(ctx.run.out / f"playwright-{part}")]
    result = subprocess.run(argv, cwd=work_e2e.REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=900, shell=os.name == "nt")
    (ctx.run.out / f"playwright_{part}.log").write_text(f"exit={result.returncode}\n{result.stdout}\n{result.stderr}",
                                                        encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    ctx.run.record(f"playwright_{part}", result.returncode == 0 and any("1 passed" in line for line in summary),
                   exit=result.returncode, summary=summary)


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_background")
    try:
        browser = ctx.browser("Background E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Background E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        name = f"背景執行 {int(time.time())}"
        project_id, sha = work_e2e.new_project(browser, name)
        work = work_e2e.Work(browser, project_id)
        work.call("POST", f"/control/projects/{project_id}/documents", {
            "path": "guide.md", "content": product.FIXED_GUIDE, "replace": True, "expected_sha256": sha,
            "idempotency_key": product.key("web-doc")})
        server = goal_run_survives(ctx, work, server)
        goal_is_closed_by_a_person(run, work)
        spreadsheet_to_csv(ctx, browser, work)
        if args.playwright:
            playwright_part(ctx, args, "before", name)
        server = approved_request_is_found_again(ctx, work, server)
        if args.playwright:
            playwright_part(ctx, args, "after", name)
        else:
            identity.note(run, "playwright_background", "SKIPPED", reason="run without --playwright")
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def write_result(args: argparse.Namespace, run: dogfood.Run, started: float) -> bool:
    counts = {status: sum(1 for step in run.steps if step["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work_e2e.REPO, capture_output=True, text=True).stdout.strip()
    target = run.out / "BACKGROUND_RUN_E2E_RESULT.json"
    target.write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "FAIL" if counts["FAIL"] else "PASS", "commit": head, "counts": counts,
        "seconds": int(time.time() - started), "finished": datetime.now(UTC).isoformat(),
        "options": {"playwright": args.playwright}, "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    print(f"BACKGROUND RUN E2E {'FAIL' if counts['FAIL'] else 'PASS'} {counts} -> {target}", flush=True)
    return not counts["FAIL"]


def main(argv: list[str] | None = None) -> int:
    args = work_e2e.parse(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-background-e2e-"))
    cluster = dogfood.Cluster(args.pg_bin, root, args.pg_port) if args.pg_bin else None
    started = time.time()
    try:
        for name, port in (("api", args.api_port), ("web", args.web_port), ("postgres", args.pg_port if cluster else 0)):
            if port and identity.port_busy(port):
                raise RuntimeError(f"{name} port {port} is already in use")
        if cluster:
            cluster.start()
        env = identity.prepare(args, run, root, "" if cluster else os.environ.get("PADOS_DB_PASSWORD", ""))
        env.update({"PADOS_STEP_DRIVER_ENABLED": "true", "PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS": "3600",
                    "PADOS_SETTINGS_FILE": str(root / "runtime" / "local" / "settings.json")})
        exercise(args, run, root, env)
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("unexpected_failure", False, error=f"{type(exc).__name__}: {exc}"[:800])
    finally:
        if cluster:
            cluster.stop()
        with contextlib.suppress(OSError):
            shutil.rmtree(root, ignore_errors=True)
    return 0 if write_result(args, run, started) else 1


if __name__ == "__main__":
    raise SystemExit(main())
