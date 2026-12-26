# SPDX-License-Identifier: AGPL-3.0-only
"""Live walk through the Control Center: nobody hits a dead end or loses their place, against a real ``pados serve``.

Same bootstrap as scripts/dogfood/planning_e2e.py (``pados init``, a loopback PostgreSQL, the lane migrations, browser
pairing). Over HTTP it fills two synthetic projects: goals with dates that collide, a document in the knowledge base, a
note, a proposed decision, a saved conversation and a submitted plan whose check will find a broken link. It proves:

  1. text search finds the passage and the note, and with a lower ceiling only counts what it leaves out
  2. the order of the projects is kept, and an order made from an old screen is refused
  3. with ``--playwright``: web/e2e/everyday-live.spec.ts walks the pages in a real browser, from the approval over the
     failed run to the new plan, and visits every page at 390 pixels and with the keyboard (screenshots to ``--evidence``)

Evidence: ``<out>/EVERYDAY_E2E_RESULT.json`` (``pados.everyday-e2e.v1``). Exit 0 only when no step FAILED.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import knowledge_e2e as knowledge  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import planning_e2e as planning  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as work_e2e  # noqa: E402 - shared helpers (unchanged)

CONTRACT = "pados.everyday-e2e.v1"
SPEC = "e2e/everyday-live.spec.ts"
PAPER = "# 印刷規格\n\n封面使用雪銅紙，內頁使用再生紙。\n"


def fill(ctx: identity.Context, browser: identity.Browser, plan: planning.Plan, other: planning.Plan) -> dict[str, Any]:
    """Two projects as a person would leave them in the evening."""
    plan.create("使用手冊沒有壞連結")
    task = plan.add("檢查手冊連結")
    plan.post(f"tasks/{task['id']}/edit", {"title": task["title"], "work_kind": "CHECK_LINKS", "expected_revision": task["revision"],
                                           "planning": {"due_date": planning.day(2)}})
    other.create("印刷廠的準備")
    other.manual("確認再生紙", due_date=planning.day(2))
    plan.post("confirm", {"expected_hash": plan.page["goal"]["content_hash"]})
    submitted = plan.submit()
    base = knowledge.Knowledge(ctx, browser, plan.project_id)
    imported = base.finished(base.upload("paper.md", PAPER.encode("utf-8"), title="印刷規格", classification="CONFIDENTIAL"))
    note = plan.project("memory/notes", {"title": "紙張", "text": "內頁一律使用再生紙。", "idempotency_key": product.key("web-note")})
    proposal = plan.project("memory/decisions", {"question": "用哪種封面？", "decision": "雪銅紙", "reason": "耐用"})
    chat = plan.call("POST", "/control/chat/conversations", {"project_id": plan.project_id, "title": "封面的討論"})
    ctx.run.record("two_projects_filled", submitted == (200, None) and imported["status"] == "SUCCEEDED" and note[0] == 200
                   and proposal[0] == 200 and chat[0] == 200, submitted=submitted, imported=[imported["status"], imported["error_code"]], note=note[0],
                   proposal=proposal[0], chat=chat[0])
    return dict(chat[1]["conversation"])


def text_search(run: dogfood.Run, plan: planning.Plan, other: planning.Plan) -> None:
    def ask(ceiling: str, project: str = "") -> dict[str, Any]:
        tail = f"&project_id={project}" if project else ""
        return dict(plan.call("GET", f"/control/search/text?q={quote('再生紙')}&ceiling={ceiling}{tail}")[1])

    found, low, elsewhere = ask("RESTRICTED"), ask("INTERNAL"), ask("RESTRICTED", other.project_id)
    run.record("text_search_keeps_to_levels_and_projects", [hit["title"] for hit in found["memories"]] == ["紙張"]
               and len(found["documents"]) == 1 and "再生紙" in found["documents"][0]["text"] and low["documents"] == []
               and low["withheld"]["documents"] == 1 and (elsewhere["documents"], elsewhere["memories"]) == ([], []),
               found=len(found["documents"]), withheld=low["withheld"], unavailable=found["unavailable"])


def project_order(run: dogfood.Run, plan: planning.Plan) -> None:
    path = f"/control/project-order?day={planning.day(0)}"
    today = plan.call("GET", f"/control/today?day={planning.day(0)}")[1]
    shown = [row["id"] for row in today["portfolio"]]
    turned = plan.call("POST", path, {"order": shown[::-1], "expected": shown})
    stale = plan.call("POST", path, {"order": shown, "expected": shown})
    kept = [row["id"] for row in plan.call("GET", f"/control/today?day={planning.day(0)}")[1]["portfolio"]]
    days = [row["date"] for row in today["conflicts"]["same_day"]]
    run.record("the_order_is_a_persons_and_the_dates_collide", len(shown) > 1 and kept == shown[::-1] and [row["id"] for row in turned[1]["portfolio"]] == shown[::-1]
               and stale[0] == 409 and planning.day(2) in days, stale=stale[0], days=days)


def playwright(ctx: identity.Context, args: argparse.Namespace, names: tuple[str, str], chat_id: str) -> None:
    run, evidence = ctx.run, args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    env = {key: value for key, value in os.environ.items() if not key.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_EVERYDAY_LIVE": "1", "PADOS_E2E_PYTHON": sys.executable,
                "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}", "PADOS_E2E_CHAT_ID": chat_id,
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"),
                "PADOS_E2E_PROJECT_NAME": names[0], "PADOS_E2E_OTHER_PROJECT_NAME": names[1],
                "PADOS_E2E_EVIDENCE_DIR": str(evidence), "PYTHONUTF8": "1"})
    argv = ["npx", "playwright", "test", SPEC, "--reporter=list", "--workers=1", "--output", str(run.out / "playwright")]
    result = subprocess.run(argv, cwd=dogfood.REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=1200, shell=os.name == "nt")
    (run.out / "playwright.log").write_text(f"exit={result.returncode}\n{result.stdout}\n{result.stderr}", encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    run.record("playwright_everyday", result.returncode == 0 and summary != [] and all("passed" in s for s in summary),
               exit=result.returncode, summary=summary, screenshots=len(list(evidence.glob("*.png"))))


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_everyday")
    try:
        browser = ctx.browser("Everyday E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Everyday E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        tag = int(time.time())
        names = (f"手冊 {tag}", f"印刷 {tag}")
        plan, other = (planning.Plan(browser, work_e2e.new_project(browser, name)[0]) for name in names)
        chat = fill(ctx, browser, plan, other)
        text_search(run, plan, other)
        project_order(run, plan)
        if args.playwright:
            playwright(ctx, args, names, str(chat["id"]))
        else:
            identity.note(run, "playwright_everyday", "SKIPPED", reason="run without --playwright")
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def write_result(run: dogfood.Run, started: float) -> bool:
    passed = not any(step["status"] == "FAIL" for step in run.steps)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=dogfood.REPO, capture_output=True, text=True).stdout.strip()
    (run.out / "EVERYDAY_E2E_RESULT.json").write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": head,
        "seconds": int(time.time() - started), "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    sys.stdout.write(f"EVERYDAY E2E {'PASS' if passed else 'FAIL'}\n")
    return passed


def main(argv: list[str] | None = None) -> int:
    args = work_e2e.parse(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-everyday-e2e-"))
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
    return 0 if write_result(run, started) else 1


if __name__ == "__main__":
    raise SystemExit(main())
