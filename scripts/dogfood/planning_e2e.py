# SPDX-License-Identifier: AGPL-3.0-only
"""Live planning E2E: dates, board, links between projects, today, search, archive and files against a real ``pados serve``.

Same bootstrap as scripts/dogfood/work_management_e2e.py (``pados init``, a loopback PostgreSQL, the lane migrations,
browser pairing). With the paired session only:

  1. a task gets dates, a priority, a milestone and an owner; a stale edit is refused with its code
  2. a task waits for a task of another project: it is blocked, a circle over the two projects is refused, and it is
     ready again when the other one was reported done
  3. the board offers only the moves the service makes; today gives the same order twice and starts nothing
  4. the plan goes out as a file and into the other project as drafts; the CSV file runs no formula
  5. search finds Chinese names, and only those of the project it is limited to
  6. a renamed project keeps its folder; an archived one refuses changes until it is restored
  7. with ``--playwright``: web/e2e/planning-live.spec.ts uses the pages by hand in a real browser (screenshots at 1366
     and 390 px to ``--evidence``)

Evidence: ``<out>/PLANNING_E2E_RESULT.json`` (``pados.planning-e2e.v1``). Exit 0 only when no step FAILED.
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
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as work_e2e  # noqa: E402 - shared helpers (unchanged)

REPO = dogfood.REPO
CONTRACT = "pados.planning-e2e.v1"
SPEC = "e2e/planning-live.spec.ts"
TODAY = date.today()


class Plan(work_e2e.Work):
    """One goal of one project with manual tasks."""

    def manual(self, title: str, **planning: Any) -> dict[str, Any]:
        self.post("tasks", {"title": title, "work_kind": None, "planning": planning or None,
                            "idempotency_key": product.key("web-task")})
        return self.task(title)

    def project(self, tail: str, body: Any = None) -> tuple[int, Any]:
        path = f"/control/projects/{self.project_id}/{tail}"
        status, reply = self.call("GET" if body is None else "POST", path, body)
        if status != 200:
            code = identity.Reply(status, [], json.dumps(reply)).code
            return status, code.split(":")[0] if code else None
        return status, reply

    def report(self, title: str, done: bool = True) -> tuple[int, str | None]:
        task = self.task(title)
        return self.post(f"tasks/{task['id']}/report", {"done": done, "expected_revision": task["revision"]})


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def planning_rules(run: dogfood.Run, plan: Plan) -> None:
    plan.create("出版使用手冊")
    _, made = plan.project("milestones", {"title": "測試版", "due_date": day(5), "idempotency_key": product.key("web-ms")})
    stone = made["milestones"][0]["id"]
    task = plan.manual("列印手冊", start_date=day(-3), due_date=day(-1), priority="HIGH", milestone_id=stone, owner_label="編輯組")
    body = {"title": task["title"], "work_kind": None, "planning": {"due_date": day(1), "priority": "URGENT"}}
    saved = plan.post(f"tasks/{task['id']}/edit", {**body, "expected_revision": task["revision"]})
    stale = plan.post(f"tasks/{task['id']}/edit", {**body, "expected_revision": task["revision"]})
    now = plan.task("列印手冊")
    run.record("planning_is_edited_with_the_revision", task["milestone_id"] == stone and saved == (200, None)
               and stale == (409, "TASK_CHANGED_SINCE_READ") and (now["due_date"], now["priority"]) == (day(1), "URGENT"),
               saved=saved, stale=stale)


def link_rules(run: dogfood.Run, plan: Plan, other: Plan) -> None:
    other.create("印刷廠的準備")
    needed, task = other.manual("確認紙張", due_date=day(6)), plan.manual("寄送手冊", due_date=day(3))

    def ends(near: Plan, far: Plan, own: str, needs: str) -> dict[str, Any]:
        return {"relation": "DEPENDS_ON", "task_id": own, "to_project_id": far.project_id, "to_goal_id": far.goal_id,
                "to_task_id": needs}

    linked = plan.post("links", ends(plan, other, task["id"], needed["id"]))
    blocked = plan.task("寄送手冊")
    circle = other.post("links", ends(other, plan, needed["id"], task["id"]))
    conflict = [item["code"] for item in plan.project("planning")[1]["conflicts"]]
    shown = [link["title"] for link in other.read()["links"]]
    other.report("確認紙張")
    plan.read()
    run.record("a_task_waits_for_another_project", linked == (200, None) and blocked["state"] == "BLOCKED"
               and circle == (409, "TASK_DEPENDENCY_CYCLE") and shown == ["寄送手冊"]
               and conflict == ["DUE_BEFORE_PREREQUISITE"] and plan.task("寄送手冊")["state"] == "READY",
               blocked=blocked["state"], circle=circle, conflict=conflict, shown_on_the_other_side=shown)


def board_and_today(run: dogfood.Run, plan: Plan) -> None:
    plan.add("檢查所有連結")
    cards = {card["title"]: card for card in plan.project("planning")[1]["goals"][0]["tasks"]}
    runs, manual = cards["檢查所有連結"]["moves"], cards["列印手冊"]["moves"]
    forged = plan.report("檢查所有連結")
    run.record("the_board_offers_only_what_the_service_does", all(move["action"] is None for move in runs.values())
               and [key for key, move in manual.items() if move["action"]] == ["DONE"]
               and forged[1] == "TASK_STATE_COMES_FROM_EXECUTION", reasons={k: v["reason"] for k, v in runs.items()})
    path = f"/control/today?day={TODAY.isoformat()}"
    (first_http, first), (_, second) = plan.call("GET", path), plan.call("GET", path)
    titles = [(item["title"], [reason["code"] for reason in item["reasons"]]) for item in first["suggested"]]
    run.record("today_is_the_same_twice_and_starts_nothing", first_http == 200 and first == second
               and titles[0] == ("列印手冊", ["DUE_SOON", "PRIORITY_URGENT"]) and first["running"] == [], suggested=titles)


def file_rules(run: dogfood.Run, plan: Plan, other: Plan) -> None:
    plan.manual("=1+1")
    _, exported = plan.project("export")
    document = exported["document"]
    status, preview = other.project("import/preview", {"document": document})
    before = len(other.call("GET", other.root)[1]["goals"])
    body = {"document": document, "expected_digest": preview["digest"], "idempotency_key": product.key("web-import")}
    (first, made), (again, _) = other.project("import", body), other.project("import", body)
    goals = other.call("GET", other.root)[1]["goals"]
    drafts = [goal["status"] for goal in goals if goal["id"] == made["goals"][0]["goal_id"]]
    wrong = other.project("import/preview", {"document": {**document, "schema_version": "other"}})
    content = plan.project("export/tasks-csv")[1]["content"]
    text = json.dumps(document, ensure_ascii=False)
    run.record("a_plan_goes_out_and_comes_in_as_a_draft", (status, first, again) == (200, 200, 200) and before == 1
               and len(goals) == 2 and drafts == ["DRAFT"] and wrong[1] == "IMPORT_SCHEMA_UNKNOWN"
               and plan.project_id not in text and "'=1+1" in content and ",=1+1" not in content,
               goals=len(goals), drafts=drafts, wrong=wrong)


def search_rules(run: dogfood.Run, plan: Plan, other: Plan) -> None:
    def titles(kind: str, words: str, project: str = "") -> list[str]:
        _, found = plan.call("GET", f"/control/search?q={quote(words)}" + (f"&project_id={project}" if project else ""))
        return [hit["title"] for hit in found["groups"][kind]]

    everywhere, limited = titles("tasks", "紙張"), titles("tasks", "紙張", plan.project_id)
    files = titles("files", "guide", plan.project_id)
    run.record("search_finds_chinese_and_keeps_to_the_project", everywhere == ["確認紙張"] and limited == []
               and files == ["guide.md"], everywhere=everywhere, limited=limited, files=files)


def project_rules(run: dogfood.Run, plan: Plan, name: str) -> None:
    _, before = plan.project("work")
    folder, new = before["project"]["folder"], f"{name} 改名"
    renamed = plan.project("rename", {"name": new, "expected_name": name})
    stale = plan.project("rename", {"name": "x", "expected_name": name})
    archived = plan.project("archive", {"expected_name": new})[0]
    refused = plan.post("tasks", {"title": "x", "idempotency_key": product.key("web-task")})
    restored = plan.project("restore", {"expected_name": new})[0]
    allowed = plan.report("列印手冊")
    run.record("rename_archive_and_restore", renamed[1]["project"]["folder"] == folder and archived == restored == 200
               and stale == (409, "PROJECT_CHANGED_SINCE_READ") and refused == (409, "PROJECT_IS_ARCHIVED")
               and allowed == (200, None), refused=refused, stale=stale)


def playwright(ctx: identity.Context, args: argparse.Namespace, names: tuple[str, str]) -> None:
    run, evidence = ctx.run, args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_PLANNING_LIVE": "1", "PADOS_E2E_PYTHON": sys.executable,
                "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"),
                "PADOS_E2E_PROJECT_NAME": names[0], "PADOS_E2E_OTHER_PROJECT_NAME": names[1],
                "PADOS_E2E_EVIDENCE_DIR": str(evidence), "PYTHONUTF8": "1"})
    argv = ["npx", "playwright", "test", SPEC, "--reporter=list", "--workers=1", "--output", str(run.out / "playwright")]
    result = subprocess.run(argv, cwd=REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=900, shell=os.name == "nt")
    (run.out / "playwright.log").write_text(f"exit={result.returncode}\n{result.stdout}\n{result.stderr}", encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    run.record("playwright_planning", result.returncode == 0 and summary != [] and all("passed" in s for s in summary),
               exit=result.returncode, summary=summary, screenshots=sorted(p.name for p in evidence.glob("*.png")))


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_planning")
    try:
        browser = ctx.browser("Planning E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Planning E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        tag = int(time.time())
        name, second = f"手冊 {tag}", f"印刷 {tag}"
        plan = Plan(browser, work_e2e.new_project(browser, name)[0])
        other = Plan(browser, work_e2e.new_project(browser, second)[0])
        planning_rules(run, plan)
        link_rules(run, plan, other)
        board_and_today(run, plan)
        file_rules(run, plan, other)
        search_rules(run, plan, other)
        project_rules(run, plan, name)
        if args.playwright:
            playwright(ctx, args, (f"{name} 改名", second))
        else:
            identity.note(run, "playwright_planning", "SKIPPED", reason="run without --playwright")
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def write_result(args: argparse.Namespace, run: dogfood.Run, started: float) -> bool:
    passed = not any(step["status"] == "FAIL" for step in run.steps)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    counts = {status: sum(1 for s in run.steps if s["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    (run.out / "PLANNING_E2E_RESULT.json").write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": head,
        "platform": platform.platform(), "python": sys.version.split()[0], "seconds": int(time.time() - started),
        "finished": datetime.now(UTC).isoformat(), "counts": counts, "playwright": args.playwright, "steps": run.steps},
        indent=2, default=str), encoding="utf-8")
    sys.stdout.write(f"PLANNING E2E {'PASS' if passed else 'FAIL'} {counts}\n")
    return passed


def main(argv: list[str] | None = None) -> int:
    args = work_e2e.parse(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-planning-e2e-"))
    db_pass = "" if args.pg_bin else os.environ.get("PADOS_DB_PASSWORD", "")
    cluster = dogfood.Cluster(args.pg_bin, root, args.pg_port) if args.pg_bin else None
    started = time.time()
    try:
        for name, port in (("api", args.api_port), ("web", args.web_port), ("postgres", args.pg_port if cluster else 0)):
            if port and identity.port_busy(port):
                raise RuntimeError(f"{name} port {port} is already in use")
        if cluster:
            cluster.start()
        env = identity.prepare(args, run, root, db_pass)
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
