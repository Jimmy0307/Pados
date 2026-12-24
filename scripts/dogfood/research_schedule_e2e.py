# SPDX-License-Identifier: AGPL-3.0-only
"""Live E2E of schedules and research campaigns, with real clocks, two real servers and synthetic documents.

Reuses the bootstrap of background_run_e2e.py (``pados init``, lane migrations, browser pairing, step driver on).

  1. a schedule for the next minute, with TWO servers on one database: one request, no run before the approval, and after
     the approval the run starts by itself; the decisions page names the schedule
  2. the servers are off when two schedules are due: after the restart one asks once late, the other notes a missed time
  3. a new document version asks for the work with that version; a newer one replaces the waiting request
  4. a campaign: passages, a checked and a forged quote, comparison, and a report whose citations are all in its own list
     of sources with the digest of the exact document version; the budget counts the steps
  5. with ``--playwright``: web/e2e/research-schedule-live.spec.ts does both by hand

Not here: a request that nobody answers (an hour at least); tests/integration/test_schedules_postgres.py moves the clock.
Evidence: ``<out>/RESEARCH_SCHEDULE_E2E_RESULT.json``. Exit 0 only when no step FAILED. Loopback only.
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
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import background_run_e2e as background  # noqa: E402 - shared helpers (unchanged)
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import knowledge_e2e as knowledge  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as work_e2e  # noqa: E402 - shared helpers (unchanged)

CONTRACT = "pados.research-schedule-e2e.v1"
SPEC = "e2e/research-schedule-live.spec.ts"
WET = "The beds with compost held more water after ten dry days."
DRY = "In the sandy beds the compost made no difference to the water."
LATE_SECONDS = 600  # pados.schedules.rules.ON_TIME
FIRST = f"# Garden notes\n\n{WET}\n\nThe paths were swept on Monday.\n"
SECOND = f"# Second garden\n\n{DRY}\n"


class Work(work_e2e.Work):
    """As there, with the browser itself for files that are not JSON."""

    def __init__(self, browser: identity.Browser, project_id: str) -> None:
        super().__init__(browser, project_id)
        self.browser = browser


class Schedules:
    def __init__(self, work: Work) -> None:
        self.work, self.root = work, f"/control/projects/{work.project_id}/schedules"

    def create(self, title: str, **change: Any) -> dict[str, Any]:
        body = {"title": title, "text": "", "work_kind": "CHECK_LINKS", "inputs": {}, "trigger": "TIME",
                "idempotency_key": product.key("schedule"), **change}
        status, reply = self.work.call("POST", self.root, body)
        if status != 200:
            raise RuntimeError(f"schedule refused: {status} {reply}")
        return dict(reply["schedule"])

    def read(self, schedule_id: str) -> dict[str, Any]:
        return dict(self.work.call("GET", f"/control/schedules/{schedule_id}")[1]["schedule"])

    def wait(self, schedule_id: str, ready: Callable[[list[dict[str, Any]]], bool], seconds: float = 150) -> dict[str, Any]:
        deadline = time.monotonic() + seconds
        while True:
            found = self.read(schedule_id)
            if ready(found["history"]) or time.monotonic() > deadline:
                return found
            time.sleep(1)


def soon(ahead: int = 1) -> dict[str, Any]:
    """The rule "once" for a minute that is at least 15 seconds away."""
    at = datetime.now(UTC) + timedelta(minutes=ahead, seconds=15)
    return {"repeat": "ONCE", "at": f"{at:%H:%M}", "on": f"{at:%Y-%m-%d}", "time_zone": "UTC"}


def states(found: dict[str, Any]) -> list[str]:
    return [str(item["state"]) for item in found["history"]]


def approve(work: Work, request_id: str) -> int:
    requests = background.Requests(work)
    return requests.approve(requests.run(request_id))


def asks_then_runs(ctx: identity.Context, work: Work) -> None:
    schedules, requests = Schedules(work), background.Requests(work)
    other = identity.free_port()
    second = dogfood.start_server(ctx.run, {**ctx.env, "PADOS_API_PORT": str(other)}, other, "serve_schedules_second")
    try:
        made = schedules.create("連結檢查", **soon())
        found = schedules.wait(made["id"], lambda history: bool(history))
        time.sleep(12)  # the other server has looked too
        found = schedules.read(made["id"])
        request = str(found["history"][0]["request_id"]) if found["history"] else ""
        waiting = requests.run(request)
        named = [item["evidence"]["schedule"]["title"] for item in work.items("decisions") if item["evidence"].get("schedule")]
        approved = approve(work, request)
        after = schedules.wait(made["id"], lambda history: history[0]["loop_status"] in product.STOPPED)
    finally:
        dogfood.stop_server(second)
    ctx.run.record("a_due_schedule_asks_once_and_runs_after_the_approval", made["status"] == "ACTIVE" and states(found) == ["ASKED"]
                   and waiting["state"] == "WAITING_APPROVAL" and waiting["loop_id"] is None and named == ["連結檢查"]
                   and approved == 200 and states(after) == ["STARTED"] and after["history"][0]["loop_status"] == "COMPLETED"
                   and after["status"] == "ENDED", due=made["next_run_at"], before=waiting["state"], servers=2,
                   history=after["history"], status=after["status"])


def asleep(ctx: identity.Context, work: Work, server: subprocess.Popen[str]) -> subprocess.Popen[str]:
    schedules = Schedules(work)
    late = schedules.create("補問一次", late="RUN_ONCE", **soon())
    skip = schedules.create("略過", late="SKIP", **soon())
    dogfood.stop_server(server)
    due = datetime.fromisoformat(max(late["next_run_at"], skip["next_run_at"]))
    # The server counts a time as missed when it is more than some minutes old, so the pause is really that long.
    time.sleep(max(0.0, (due - datetime.now(UTC)).total_seconds()) + LATE_SECONDS + 20)
    server = dogfood.start_server(ctx.run, ctx.env, ctx.api_port, "serve_schedules_restarted")
    asked = schedules.wait(late["id"], lambda history: bool(history), 60)
    missed = schedules.wait(skip["id"], lambda history: bool(history), 60)
    done = work.call("POST", f"/control/schedules/{late['id']}/delete", {"expected_revision": asked["revision"]})
    withdrawn = background.Requests(work).run(str(asked["history"][0]["request_id"]))["state"] if asked["history"] else ""
    ctx.run.record("after_a_pause_one_asks_late_and_one_skips", states(asked) == ["ASKED"] and states(missed) == ["MISSED"]
                   and missed["history"][0]["request_id"] is None and done[0] == 200 and withdrawn == "REFUSED",
                   late=states(asked), skip=states(missed), deleted=done[0], request_after_delete=withdrawn)
    return server


def import_text(source: knowledge.Knowledge, name: str, content: str, **options: str) -> str:
    return str(source.finished(source.upload(name, content.encode(), **options))["status"])


def titled(source: knowledge.Knowledge) -> list[dict[str, Any]]:
    """notes.md, then second.md."""
    return sorted(source.call("GET", "/documents")[1]["documents"], key=lambda item: str(item["latest_version"]["file_name"]))


def new_versions(ctx: identity.Context, work: Work, source: knowledge.Knowledge, document: str) -> None:
    schedules = Schedules(work)
    table = {"hypotheses": [{"key": "H1", "statement": "Compost keeps water", "terms": "compost"}], "language": "en",
             "documents": [{"document_id": document, "version": 1}]}
    made = schedules.create("新版本", trigger="DOCUMENT", work_kind="RESEARCH_FIND_PASSAGES", inputs=table, document_id=document)
    imported = [import_text(source, "notes.md", FIRST + "\nA compost line of version two.\n", document_id=document)]
    second = schedules.wait(made["id"], lambda history: bool(history), 60)
    imported.append(import_text(source, "notes.md", FIRST + "\nA compost line of version three.\n", document_id=document))
    third = schedules.wait(made["id"], lambda history: len(history) > 1, 60)
    request = str(third["history"][0]["request_id"])
    approve(work, request)
    after = schedules.wait(made["id"], lambda history: history[0]["loop_status"] in product.STOPPED, 90)
    text = output(ctx, work, request, "passages.json")
    work.call("POST", f"/control/schedules/{made['id']}/pause", {"expected_revision": after["revision"]})
    ctx.run.record("a_new_document_version_asks_and_replaces", imported == ["SUCCEEDED"] * 2 and states(second) == ["ASKED"]
                   and states(third) == ["ASKED", "REPLACED"] and third["history"][0]["document_version"] == 3
                   and after["history"][0]["loop_status"] == "COMPLETED" and "version three" in text and "version two" not in text,
                   imported=imported, history=[(item["state"], item["document_version"]) for item in after["history"]])


def output(ctx: identity.Context, work: Work, request_id: str, name: str) -> str:
    for item in background.Requests(work).outputs(request_id):
        if item["name"] == name:
            return str(work.browser.send("GET", f"/control/jobs/{item['job_id']}/outputs/{name}").text)
    return ""


class Research:
    def __init__(self, ctx: identity.Context, work: Work) -> None:
        self.ctx, self.work, self.root = ctx, work, f"/control/projects/{work.project_id}/research"
        self.now: dict[str, Any] = {}

    def send(self, tail: str, body: dict[str, Any]) -> tuple[int, Any]:
        status, reply = self.work.call("POST", f"{self.root}{tail}", body)
        if status == 200 and "campaign" in reply:
            self.now = reply["campaign"]
        return status, reply

    def edit(self, **change: Any) -> int:
        return self.send(f"/{self.now['goal_id']}/edit", {**self.now["dossier"], **change, "expected_revision": self.now["revision"]})[0]

    def step(self, kind: str) -> tuple[str, str]:
        """Asked, approved and started by a person; the loop's end and the request."""
        status, reply = self.send(f"/{self.now['goal_id']}/steps", {
            "kind": kind, "expected_revision": self.now["revision"], "idempotency_key": product.key("step")[:40]})
        if status != 200:
            return f"REFUSED {reply}", ""
        requests, request = background.Requests(self.work), str(reply["run"]["id"])
        requests.approve(reply["run"])
        requests.start(request)
        end = background.wait_for(lambda: requests.run(request)["loop_status"])
        if end == "WAITING_HUMAN":  # it found something; the person has seen it and ends it
            self.work.call("POST", f"/control/loops/{requests.run(request)['loop_id']}/cancel", {})
        self.now = self.work.call("GET", f"{self.root}/{self.now['goal_id']}")[1]["campaign"]
        return end, request


def campaign(ctx: identity.Context, work: Work, documents: list[dict[str, Any]]) -> None:
    research = Research(ctx, work)
    refs = [{"document_id": item["id"], "version": item["latest_version"]["ordinal"]} for item in documents]
    made, _ = research.send("", {
        "question": "Does compost keep water in the soil?", "criteria": ["Only measured beds"], "last_day": None, "documents": refs,
        "hypotheses": [{"key": "H1", "statement": "Compost keeps water", "terms": "compost, water"}], "budget_steps": "5",
        "enough_quotes": "2", "language": "en", "idempotency_key": product.key("research")[:60]})
    early = research.now["refusals"]["RESEARCH_FIND_PASSAGES"]
    goal = f"/control/projects/{work.project_id}/goals/{research.now['goal_id']}/confirm"
    confirmed = work.call("POST", goal, {"expected_hash": research.now["content_hash"]})[0]
    research.now = work.call("GET", f"{research.root}/{research.now['goal_id']}")[1]["campaign"]
    found, request = research.step("RESEARCH_FIND_PASSAGES")
    passages = json.loads(output(ctx, work, request, "passages.json") or "{}").get("passages", [])
    row = {"hypothesis": "H1", "stance": "FOR"}
    quotes = [{**row, "document": "D1", "quote": WET},
              {**row, "document": "D2", "quote": DRY, "stance": "AGAINST"},
              {**row, "document": "D1", "quote": "Compost doubles the harvest of every garden."}]
    edited = research.edit(evidence=quotes)
    forged_end, forged = research.step("RESEARCH_EVIDENCE_TABLE")
    table = output(ctx, work, forged, "evidence.json")
    edited = max(edited, research.edit(evidence=quotes[:2], discussion="The beds stayed wetter [E1], but not in sand [E2].",
                                       discussion_origin="PERSON"))
    ends = [research.step(kind) for kind in ("RESEARCH_EVIDENCE_TABLE", "RESEARCH_COMPARISON", "RESEARCH_REPORT")]
    report, record = (output(ctx, work, ends[2][1], name) for name in ("research-report.md", "research-report.json"))
    cited, sources = set(re.findall(r"(?<!\\)\[(E\d+)\]", report)), json.loads(record or "{}")
    ctx.run.record("a_campaign_ends_in_a_report_with_exact_sources", made == confirmed == edited == 200
                   and early == "RESEARCH_QUESTION_NOT_CONFIRMED" and found == "COMPLETED" and len(passages) >= 2
                   and [end for end, _ in ends] == ["COMPLETED"] * 3 and cited == {"E1", "E2"} and forged_end == "WAITING_HUMAN"
                   and "QUOTE_NOT_FOUND" in table
                   and all(hashlib.sha256(text.encode()).hexdigest() in record for text in (FIRST, SECOND)) and research.now["used"] == 5,
                   early=early, forged_quote=forged_end, passages=len(passages), ends=ends, cited=sorted(cited), used=research.now["used"],
                   evidence=table[:1500], report=report[:3000], record_keys=sorted(sources))


def playwright(ctx: identity.Context, args: argparse.Namespace, project_name: str) -> None:
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_RESEARCH_LIVE": "1", "PADOS_E2E_PYTHON": sys.executable,
                "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"),
                "PADOS_E2E_PROJECT_NAME": project_name, "PADOS_E2E_EVIDENCE_DIR": str(evidence), "PYTHONUTF8": "1"})
    argv = ["npx", "playwright", "test", SPEC, "--reporter=list", "--workers=1", "--output", str(ctx.run.out / "playwright")]
    result = subprocess.run(argv, cwd=work_e2e.REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=900, shell=os.name == "nt")
    (ctx.run.out / "playwright.log").write_text(f"exit={result.returncode}\n{result.stdout}\n{result.stderr}", encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    ctx.run.record("playwright_research_and_schedules", result.returncode == 0 and any("2 passed" in line for line in summary),
                   exit=result.returncode, summary=summary, screenshots=sorted(p.name for p in evidence.glob("*.png")))


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_schedules")
    try:
        browser = ctx.browser("Schedules E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Schedules E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        name = f"花園研究 {int(time.time())}"
        project_id, sha = work_e2e.new_project(browser, name)
        work = Work(browser, project_id)
        work.call("POST", f"/control/projects/{project_id}/documents", {  # its links are whole, so a check completes
            "path": "guide.md", "content": product.FIXED_GUIDE, "replace": True, "expected_sha256": sha,
            "idempotency_key": product.key("web-doc")})
        source = knowledge.Knowledge(ctx, browser, project_id)
        imported = [import_text(source, "notes.md", FIRST), import_text(source, "second.md", SECOND)]
        documents = titled(source)
        run.record("synthetic_documents_imported", imported == ["SUCCEEDED"] * 2 and len(documents) == 2, imported=imported)
        asks_then_runs(ctx, work)
        campaign(ctx, work, documents)
        new_versions(ctx, work, source, str(documents[0]["id"]))
        if args.playwright:
            playwright(ctx, args, name)
        else:
            identity.note(run, "playwright_research_and_schedules", "SKIPPED", reason="run without --playwright")
        server = asleep(ctx, work, server)
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def write_result(args: argparse.Namespace, run: dogfood.Run, started: float) -> bool:
    counts = {status: sum(1 for step in run.steps if step["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work_e2e.REPO, capture_output=True, text=True).stdout.strip()
    (run.out / "RESEARCH_SCHEDULE_E2E_RESULT.json").write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "FAIL" if counts["FAIL"] else "PASS", "commit": head, "counts": counts,
        "seconds": int(time.time() - started), "finished": datetime.now(UTC).isoformat(), "playwright": args.playwright,
        "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    sys.stdout.write(f"RESEARCH SCHEDULE E2E {'FAIL' if counts['FAIL'] else 'PASS'} {counts}\n")
    return not counts["FAIL"]


def main(argv: list[str] | None = None) -> int:
    args = work_e2e.parse(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-research-e2e-"))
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
