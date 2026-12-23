# SPDX-License-Identifier: AGPL-3.0-only
"""Live web work-loop E2E: goals, tasks, plan, run, decision, recovery and settings against a real ``pados serve``.

Reuses the product work-loop bootstrap unchanged (scripts/dogfood/identity_e2e.py ``prepare``: ``pados init``, a private
loopback PostgreSQL, the lane migrations, identity sessions on, browser pairing). With the paired session only:

  1. goal → confirm → tasks → dependency; a cycle, a dependency across projects, a stale edit, and reporting an executed
     task as done are refused with their codes
  2. plan → start without approval is refused → approve → editing a task afterwards leaves the approved plan as it was
  3. start → the server is stopped and started again → goal, tasks, dependency, plan and the running loop are unchanged
  4. settings: a session can not change one; the control token can, with the revision that was read; a stale revision is
     refused; the value is in use after the restart
  5. the run goes on until its broken link stops it; it is in the recovery list with a code, and in the decision queue;
     cancel → fix the document → new plan → COMPLETED → the result waits for the Remote step-up
  6. with ``--playwright``: web/e2e/work-management-live.spec.ts does the same loop by hand in a real browser, in two
     parts with a restart between them (screenshots to ``--evidence``)

Evidence: ``<out>/WORK_MANAGEMENT_E2E_RESULT.json`` (``pados.work-management-e2e.v1``). Exit 0 only when no step
FAILED. Loopback only; never uses a port that is already taken.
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
CONTRACT = "pados.work-management-e2e.v1"
SPEC = "e2e/work-management-live.spec.ts"
LOG_LEVEL = "/control/settings/PADOS_LOG_LEVEL"


class Work:
    """One goal of one project, through the paired session only."""

    def __init__(self, browser: identity.Browser, project_id: str) -> None:
        self.api = product.Product(identity.SessionApi(browser))
        self.project_id = project_id
        self.root = f"/control/projects/{project_id}/goals"
        self.page: dict[str, Any] = {}

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        return self.api.call(method, path, body)

    def post(self, tail: str, body: Any = None) -> tuple[int, str | None]:
        """Changes the goal; keeps the page the server answered with, or gives the refusal's code."""
        status, reply = self.call("POST", f"{self.root}/{self.goal_id}/{tail}", body or {})
        if status == 200:
            self.page = reply
            return status, None
        code = identity.Reply(status, [], json.dumps(reply)).code
        return status, code.split(":")[0] if code else None

    def create(self, objective: str) -> int:
        status, reply = self.call("POST", self.root, {
            "objective": objective, "desired_outcomes": ["每個連結都能開啟"], "success_criteria": ["檢查沒有發現問題"],
            "idempotency_key": product.key("web-goal")})
        self.goal_id = reply["goal"]["id"]
        self.read()
        return status

    def read(self) -> dict[str, Any]:
        self.page = self.call("GET", f"{self.root}/{self.goal_id}")[1]
        return self.page

    def add(self, title: str) -> dict[str, Any]:
        self.post("tasks", {"title": title, "work_kind": "CHECK_LINKS", "idempotency_key": product.key("web-task")})
        return self.task(title)

    def task(self, title: str) -> dict[str, Any]:
        return next(dict(task) for task in self.page["tasks"] if task["title"] == title)

    def plan(self) -> dict[str, Any]:
        return dict(self.page["plans"][0])

    def submit(self) -> tuple[int, str | None]:
        return self.post("plans", {"expected_digest": self.page["preview"]["digest"],
                                   "idempotency_key": product.key("web-goal-plan")})

    def approve(self) -> int:
        approval = self.plan()["approval"]
        status, _ = self.call("POST", f"/control/approvals/{approval['id']}/approve", {
            "version": approval["version"], "idempotency_key": product.key("web-approve"), "reason": ""})
        self.read()
        return status

    def items(self, route: str) -> list[dict[str, Any]]:
        return [item for item in self.call("GET", f"/control/{route}")[1]["items"]
                if item.get("project_id") == self.project_id]


def new_project(browser: identity.Browser, name: str) -> tuple[str, str]:
    api = product.Product(identity.SessionApi(browser))
    _, created = api.call("POST", "/control/projects", {"name": name, "description": "",
                                                        "idempotency_key": product.key("web-project")})
    project_id = str(created["project"]["id"])
    _, written = api.call("POST", f"/control/projects/{project_id}/documents", {
        "path": "guide.md", "content": product.BROKEN_GUIDE, "idempotency_key": product.key("web-doc")})
    return project_id, str(written["document"]["sha256"])


def edit_rules(run: dogfood.Run, work: Work, other: Work) -> None:
    created = work.create("使用手冊沒有壞連結")
    first, second = work.add("檢查所有連結"), work.add("發布前再檢查一次")
    linked = work.post(f"tasks/{second['id']}/dependencies", {"depends_on_id": first["id"]})
    blocked = work.task("發布前再檢查一次")["state"]
    cycle = work.post(f"tasks/{first['id']}/dependencies", {"depends_on_id": second["id"]})
    other.create("另一個專案的目標")
    foreign = other.add("另一個專案的任務")
    crossed = work.post(f"tasks/{first['id']}/dependencies", {"depends_on_id": foreign["id"]})
    run.record("dependencies_are_checked_by_the_server", created == 200 and linked == (200, None) and blocked == "BLOCKED"
               and cycle == (409, "TASK_DEPENDENCY_CYCLE") and crossed[1] == "TASK_DEPENDENCY_CROSS_PROJECT",
               blocked=blocked, cycle=cycle, crossed=crossed)
    text = {"title": "檢查全部連結", "description": "", "acceptance_criteria": [], "work_kind": "CHECK_LINKS"}
    stale = work.post(f"tasks/{first['id']}/edit", {**text, "expected_revision": 99})
    forged = work.post(f"tasks/{first['id']}/report", {"done": True, "expected_revision": first["revision"]})
    run.record("stale_edits_and_forged_results_are_refused", stale == (409, "TASK_CHANGED_SINCE_READ")
               and forged[1] == "TASK_STATE_COMES_FROM_EXECUTION", stale=stale, forged=forged)


def plan_rules(run: dogfood.Run, work: Work) -> None:
    early = work.submit()
    work.post("confirm", {"expected_hash": work.page["goal"]["content_hash"]})
    submitted = work.submit()
    plan = work.plan()
    waiting = [item["kind"] for item in work.items("decisions")]
    unapproved = work.post(f"plans/{plan['id']}/start")
    approved = work.approve()
    task = work.task("檢查所有連結")
    edited = work.post(f"tasks/{task['id']}/edit", {
        "title": "檢查所有連結與圖片", "description": "", "acceptance_criteria": [], "work_kind": "CHECK_LINKS",
        "expected_revision": task["revision"]})
    kept = work.plan()
    run.record("an_approved_plan_never_changes", early[1] == "GOAL_NOT_CONFIRMED" and submitted == (200, None)
               and waiting == ["PLAN"] and unapproved[1] == "PLAN_NOT_APPROVED" and approved == 200
               and edited == (200, None) and kept["steps"] == plan["steps"] and kept["state"] == "APPROVED"
               and work.page["preview"]["differs_from_plan"] is True, early=early, unapproved=unapproved, waiting=waiting)
    started = work.post(f"plans/{plan['id']}/start")
    run.record("approved_plan_started", started == (200, None) and work.plan()["state"] == "RUNNING"
               and bool(work.plan()["loop_id"]), started=started)


def settings_rules(ctx: identity.Context, work: Work) -> None:
    operator = ctx.token_api
    _, before = work.call("GET", "/control/settings")
    body = {"value": "DEBUG", "expected_revision": before["revision"]}
    session_http, _ = work.call("PUT", LOG_LEVEL, body)
    saved_http, saved = operator.call("PUT", LOG_LEVEL, body)
    stale_http, _ = operator.call("PUT", LOG_LEVEL, body)
    invalid_http, _ = operator.call("PUT", LOG_LEVEL, {"value": "LOUD", "expected_revision": saved.get("revision")})
    ctx.run.record("settings_change_needs_the_control_token_and_the_revision", session_http == 403 and saved_http == 200
                   and saved["restart_required"] is True and stale_http == 409 and invalid_http in {409, 422},
                   session_http=session_http, saved_http=saved_http, stale_http=stale_http, invalid_http=invalid_http)


def restart(ctx: identity.Context, server: subprocess.Popen[str], name: str) -> subprocess.Popen[str]:
    dogfood.stop_server(server)
    return dogfood.start_server(ctx.run, ctx.env, ctx.api_port, name)


def after_restart(run: dogfood.Run, work: Work, before: dict[str, Any]) -> None:
    now = work.read()
    _, settings = work.call("GET", "/control/settings")
    level = next(item for part in settings["sections"] for item in part["settings"] if item["key"] == "PADOS_LOG_LEVEL")
    same = [key for key in ("goal", "tasks", "plans", "history") if now[key] == before[key]]
    run.record("everything_survives_a_restart", len(same) == 4 and level["value"] == "DEBUG"
               and level["source"] == "OWNER_SETTINGS" and settings["restart_required"] is False, same=same,
               log_level=level)


def finish(work: Work) -> str:
    """Drives the current run as the page does: one step call after the other until it stops."""
    loop_id, status = work.plan()["loop_id"], "RUNNING"
    for _ in range(12):
        code, reply = work.call("POST", f"/control/loops/{loop_id}/step", {"idempotency_key": product.key("web-step")})
        status = str(reply["loop"]["status"]) if code == 200 and "loop" in reply else f"HTTP_{code}"
        if status in product.STOPPED or status.startswith("HTTP_"):
            break
    work.read()
    return status


def recovery_rules(run: dogfood.Run, work: Work, first_sha: str) -> None:
    status = finish(work)
    problems, waiting = work.items("recovery"), work.items("decisions")
    found = work.task("發布前再檢查一次")  # its command ran, and it found the broken link
    offered = [action["id"] for action in problems[0]["actions"]] if problems else []
    (run.out / "recovery.json").write_text(json.dumps([problems, waiting], indent=2, default=str), encoding="utf-8")
    run.record("a_stopped_run_is_explained_with_safe_actions", status == "WAITING_HUMAN" and len(problems) == 1
               and bool(problems[0]["code"]) and found["state"] == "FAILED" and "cancel" in offered and [i["kind"] for i in waiting] == ["RECOVERY"],
               status=status, task=[found["state"], found["source"]], code=problems[0]["code"] if problems else None, offered=offered)
    work.call("POST", f"/control/loops/{work.plan()['loop_id']}/cancel", {})
    work.call("POST", f"/control/projects/{work.project_id}/documents", {
        "path": "guide.md", "content": product.FIXED_GUIDE, "replace": True, "expected_sha256": first_sha,
        "idempotency_key": product.key("web-doc")})
    work.read()
    second = [work.submit()[0], work.approve(), work.post(f"plans/{work.plan()['id']}/start")[0]]
    status = finish(work)
    states = {task["title"]: (task["state"], task["source"]) for task in work.page["tasks"]}
    run.record("a_new_plan_finishes_the_tasks", second == [200, 200, 200] and status == "COMPLETED"
               and set(states.values()) == {("DONE", "EXECUTION")} and work.items("recovery") == [], http=second,
               status=status, states=states)
    submitted, _ = work.call("POST", f"/control/loops/{work.plan()['loop_id']}/result-candidate", {})
    results = [(item["kind"], item["where"]) for item in work.items("decisions")]
    run.record("the_result_waits_for_the_remote_step_up", submitted == 200 and results == [("RESULT", "REMOTE_CONSOLE")],
               http=submitted, waiting=results)


def playwright_part(ctx: identity.Context, args: argparse.Namespace, part: str, project_name: str) -> None:
    run, step = ctx.run, f"playwright_work_{part}_restart"
    if identity.port_busy(args.web_port):
        run.record(step, False, reason=f"web port {args.web_port} is already in use")
        return
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_WORK_LIVE": part, "PADOS_E2E_PYTHON": sys.executable,
                "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"),
                "PADOS_E2E_PROJECT_NAME": project_name, "PADOS_E2E_EVIDENCE_DIR": str(evidence), "PYTHONUTF8": "1"})
    argv = ["npx", "playwright", "test", SPEC, "-g", part, "--reporter=list", "--workers=1", "--output",
            str(run.out / f"playwright-{part}")]
    result = subprocess.run(argv, cwd=REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=1200, shell=os.name == "nt")
    (run.out / f"{step}.log").write_text(f"$ {' '.join(argv)}\nexit={result.returncode}\n--- stdout\n{result.stdout}\n"
                                         f"--- stderr\n{result.stderr}", encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    run.record(step, result.returncode == 0 and any("1 passed" in line for line in summary)
               and not any("failed" in line or "skipped" in line for line in summary), exit=result.returncode,
               summary=summary, screenshots=sorted(p.name for p in evidence.glob("*.png")))


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_work")
    try:
        browser = ctx.browser("Work E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Work E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        tag = int(time.time())
        project_id, sha = new_project(browser, f"工作管理 {tag}")
        work, other = Work(browser, project_id), Work(browser, new_project(browser, f"另一個 {tag}")[0])
        edit_rules(run, work, other)
        plan_rules(run, work)
        settings_rules(ctx, work)
        web_name = f"網頁工作流程 {tag}"
        if args.playwright:
            playwright_part(ctx, args, "before", web_name)
        before = work.read()
        server = restart(ctx, server, "serve_work_restarted")
        after_restart(run, work, before)
        recovery_rules(run, work, sha)
        if args.playwright:
            playwright_part(ctx, args, "after", web_name)
        else:
            identity.note(run, "playwright_work", "SKIPPED", reason="run without --playwright")
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, help="screenshot directory for --playwright (default: <out>/shots)")
    parser.add_argument("--pg-bin", type=Path, help="native PostgreSQL bin dir: start a private loopback cluster")
    parser.add_argument("--pg-host", default="127.0.0.1")
    parser.add_argument("--pg-port", type=int, default=55483)
    parser.add_argument("--pg-user", default="pados")
    parser.add_argument("--api-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--web-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--playwright", action="store_true", help=f"also run web/{SPEC}")
    args = parser.parse_args(argv)
    args.api_port = args.api_port or identity.free_port()
    args.web_port = args.web_port or identity.free_port()
    args.evidence = args.evidence or args.out / "shots"
    return args


def write_result(args: argparse.Namespace, run: dogfood.Run, started: float) -> bool:
    passed = not any(step["status"] == "FAIL" for step in run.steps)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    counts = {status: sum(1 for s in run.steps if s["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    target = run.out / "WORK_MANAGEMENT_E2E_RESULT.json"
    target.write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": head,
        "platform": platform.platform(), "python": sys.version.split()[0], "seconds": int(time.time() - started),
        "finished": datetime.now(UTC).isoformat(), "counts": counts,
        "options": {"playwright": args.playwright, "pg_mode": "private-cluster" if args.pg_bin else "existing-server",
                    "api_port": args.api_port, "web_port": args.web_port},
        "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    print(f"WORK MANAGEMENT E2E {'PASS' if passed else 'FAIL'} {counts} -> {target}", flush=True)
    return passed


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-work-e2e-"))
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
        # The environment fixes a setting, so the idle time is raised here and the log level is left to the page.
        env.update({"PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS": "3600",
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
