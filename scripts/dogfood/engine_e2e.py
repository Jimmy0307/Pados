# SPDX-License-Identifier: AGPL-3.0-only
"""Live E2E of what the engine offers since 2026-12-24: a real ``pados serve`` with its step driver, a paired session, real files.

Reuses the bootstrap of kinds_e2e.py.

  1. a plan of 40 steps, far longer than 2,000 characters: the approval shows every step, and the run carries out all of them
  2. a project's own check, in the real sandbox: refused before one is registered, then run on the last commit, and refused when
     the project got a new commit after the approval
  3. the classes and functions of the project's Python files
  4. an A3 report, and an evidence pack with a quote that is in the document, one that is not, and a conflict
  5. a model connection to another computer is refused before it is saved
  6. the commands ``abilities``, ``goal``, ``schedule``, ``research``, ``machine``, ``connectivity``, ``storage records`` and
     ``provider-key`` against that server

Simulated: the owner's typed confirmation of the check (the registration calls the same functions as the command, because
this script is no person at a terminal). The commands that need a person are only checked to refuse here.

Evidence: ``<out>/KINDS_E2E_RESULT.json``. Exit 0 only when no step FAILED. Loopback only.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent))
import background_run_e2e as background  # noqa: E402 - shared helpers (unchanged)
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import kinds_e2e as kinds  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as work_e2e  # noqa: E402 - shared helpers (unchanged)

from pados.dev_factory.project_checks.sandboxed import prove  # noqa: E402
from pados.work_kinds.project_checks import ProjectCheckStore, check_of  # noqa: E402

STEPS = 40
MANUAL = "# Pump\n\nThe pump runs at 40 degrees in normal use.\n\nThe pump runs at 55 degrees in summer.\n"
MODULE = "class Pump:\n    def start(self) -> int:\n        return 1\n\n\ndef stop() -> None:\n    pass\n"
CHECK = "import app\nassert app.Pump().start() == 1\nprint('one check passed')\n"
SECTIONS = ("BACKGROUND", "CURRENT", "GOAL", "ROOT_CAUSE", "COUNTERMEASURE", "PLAN")


def long_plan(run: dogfood.Run, work: work_e2e.Work) -> None:
    work.create("四十個章節都檢查過")
    titles = [f"檢查第 {number + 1} 章的所有連結，並確認每個相對路徑都能在專案資料夾中找到對應的檔案，沒有遺漏" for number in range(STEPS)]
    for title in titles:
        work.add(title)
    work.post("confirm", {"expected_hash": work.page["goal"]["content_hash"]})
    submitted = work.submit()
    approval = work.plan()["approval"]
    seen = json.dumps(work.call("GET", f"/control/approvals/{approval['id']}")[1], ensure_ascii=False)
    shown = json.dumps(work.plan(), ensure_ascii=False)
    started = (work.approve(), work.post(f"plans/{work.plan()['id']}/start"))
    loop = str(work.plan()["loop_id"])
    status = background.wait_for(lambda: background.loop_status(work, loop), 900)
    rows = work.call("GET", f"/control/loops/{loop}/iterations")[1]["iterations"]
    run.record("a_plan_of_forty_steps_is_shown_approved_and_run", submitted == (200, None) and started == (200, (200, None))
               and all(title in shown for title in titles) and status == "COMPLETED" and len(rows) == STEPS,
               submitted=submitted, started=started, status=status, steps=len(rows), text_length=sum(map(len, titles)),
               titles_in_the_approval_record=sum(title in seen for title in titles),
               last={key: str(value)[:200] for key, value in (rows[-1] if rows else {}).items() if value})


def _git(folder: Path, *words: str) -> None:
    subprocess.run(["git", "-c", "user.name=E2E", "-c", "user.email=e2e@example.invalid", *words], cwd=folder, check=True, capture_output=True)


def project_code(ctx: identity.Context, runner: kinds.Runner, project_id: str, name: str) -> None:
    folder = next(path for path in Path(ctx.env["PADOS_PRODUCT_WORKSPACE_ROOT"]).iterdir() if (path / "guide.md").is_file())
    (folder / "app.py").write_text(MODULE, encoding="utf-8")
    (folder / "check_app.py").write_text(CHECK, encoding="utf-8")
    for words in (("init", "-q"), ("add", "app.py", "check_app.py"), ("commit", "-q", "-m", "first")):
        _git(folder, *words)
    before = runner.requests.ask("check", "PROJECT_CHECK", {"check": "tests", "language": "en"})
    check = check_of(name="tests", argv=("{python}", "check_app.py"), python=sys.executable, timeout_seconds=120)
    commit = prove(folder, check.python, Path(ctx.env["PADOS_HOME"]) / "project-checks" / UUID(project_id).hex)
    ProjectCheckStore(Path(ctx.env["PADOS_PROJECT_CHECKS"])).put(project_id, check)
    gate, status, files = runner.make("PROJECT_CHECK", {"check": "tests", "language": "en"})
    report = files.get("check-report.md", b"").decode("utf-8")
    ctx.run.record("a_registered_check_runs_in_the_real_sandbox", before[0] == 422 and "PROJECT_CHECK_NOT_REGISTERED" in str(before[1]) and gate and status == "COMPLETED"
                   and b"one check passed" in files.get("check-output.txt", b"") and commit[:7] in report,
                   project=name, before=str(before)[:200], status=status, report=report[:900])
    gate, status, files = runner.make("PYTHON_SYMBOLS", {"language": "en"})
    table = files.get("python-symbols.csv", b"").decode("utf-8-sig")
    ctx.run.record("the_symbols_of_python_files_are_listed", gate and status == "COMPLETED" and "Pump" in table and "stop" in table,
                   status=status, table=table[:500])


def commit_after_approval(ctx: identity.Context, browser: identity.Browser, name: str) -> None:
    """A project of its own, because the refused step leaves its run for a person to decide."""
    workspace = Path(ctx.env["PADOS_PRODUCT_WORKSPACE_ROOT"])
    known = set(workspace.iterdir())
    project_id, _ = work_e2e.new_project(browser, name)
    [folder] = set(workspace.iterdir()) - known
    (folder / "check_app.py").write_text("print('ran')\n", encoding="utf-8")
    for words in (("init", "-q"), ("add", "--all"), ("commit", "-q", "-m", "first")):
        _git(folder, *words)
    ProjectCheckStore(Path(ctx.env["PADOS_PROJECT_CHECKS"])).put(
        project_id, check_of(name="tests", argv=("{python}", "check_app.py"), python=sys.executable, timeout_seconds=120))
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()
    runner = kinds.Runner(ctx, browser, work_e2e.Work(browser, project_id))
    _, asked = runner.requests.ask("check", "PROJECT_CHECK", {"check": "tests", "language": "en"})
    named = commit in json.dumps(asked) and runner.requests.approve(asked) == 200
    _git(folder, "commit", "-q", "--allow-empty", "-m", "second")
    started, _ = runner.requests.start(asked["id"])
    ended = background.wait_for(lambda: runner.requests.run(asked["id"])["loop_status"])
    reason = str(runner.reason(asked["id"]))
    ctx.run.record("a_check_is_refused_when_the_approved_commit_is_not_the_last_one", named and started == 200 and ended != "COMPLETED"
                   and "PROJECT_CHECK_CHANGED" in reason and not runner.requests.outputs(asked["id"]), ended=ended, reason=reason[:300])


def reports(run: dogfood.Run, runner: kinds.Runner) -> None:
    facts = [{"section": name, "fact": f"Fact about {name}", "kind": "OBSERVATION", "source": "shift log"} for name in SECTIONS]
    gate, status, files = runner.make("A3_REPORT", {"facts": facts, "language": "en"})
    run.record("an_a3_report", gate and status == "COMPLETED" and b"# A3" in files.get("a3-report.md", b""), status=status, files=sorted(files))
    uploaded = runner.upload("manual.md", MANUAL.encode())
    rows = [("Temperature", "40", "runs at 40 degrees"), ("Temperature", "55", "runs at 55 degrees"), ("Part of a number", "5", "uns at 5"), ("Colour", "blue", "the pump is blue")]
    given = {"documents": runner.ref("manual.md"), "language": "en",
             "facts": [{"topic": topic, "value": value, "quote": quote, "document": "D1"} for topic, value, quote in rows]}
    gate, status, files = runner.make("EVIDENCE_PACK", given)
    record = json.loads(files.get("evidence-pack.json", b"{}"))
    run.record("an_evidence_pack_names_the_conflict_and_the_missing_quote", uploaded == "SUCCEEDED" and gate
               and len(record.get("conflicts", [])) == 1 and "NOT_FOUND" in json.dumps(record) and "CUTS_A_WORD" in json.dumps(record)
               and "[runs at 40 degrees]" in files.get("evidence-pack.csv", b"").decode("utf-8-sig"), status=status[:300],
               conflicts=record.get("conflicts"), states=[fact.get("state") for fact in record.get("facts", [])])


def connection(ctx: identity.Context, control_value: str) -> None:
    """The same request with an address of this computer is saved, so only the address can be the reason of the refusal."""
    headers = {"X-PADOS-Control-Token": control_value}

    def save(name: str, endpoint: str) -> identity.Reply:
        revision = ctx.http.request("GET", "/control/providers", None, headers).body["setup_revision"]
        return ctx.http.request("PUT", f"/control/providers/{name}", {"expected_revision": revision, "kind": "ollama", "display_name": "Other",
                                                                      "endpoint": endpoint}, headers)

    refused = save("other-computer", "http://192.168.7.7:11434")
    listed = ctx.http.request("GET", "/control/providers", None, headers).text
    here = save("this-computer", f"http://127.0.0.1:{identity.free_port()}")
    ctx.run.record("a_model_on_another_computer_is_refused_before_it_is_saved", refused.status == 422
                   and "PROVIDER_ENDPOINT_ON_ANOTHER_COMPUTER" in refused.text and "other-computer" not in listed and here.status == 200,
                   http=refused.status, reply=refused.text[:300], the_same_on_this_computer=here.status)


def commands(ctx: identity.Context, project_id: str) -> None:
    held = str(ctx.root / "runtime" / "local" / "control.token")
    remote, project = ["--token-file", held], ["--project", project_id]

    def pados(name: str, *words: str, **more: str) -> tuple[int, str]:
        done = subprocess.run([sys.executable, "-m", "pados.cli.main", *words], cwd=dogfood.WORK, env={**ctx.env, **more}, capture_output=True,
                              text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=120)
        (ctx.run.out / f"cli_{name}.txt").write_text(done.stdout + done.stderr, encoding="utf-8")
        return done.returncode, done.stdout + done.stderr

    able = pados("abilities", "abilities", *project, *remote)
    added = pados("goal_add", "goal", "add", *project, "--objective", "From the terminal", "--outcome", "o", "--criterion", "c", *remote)
    listed = pados("goal_list", "goal", "list", *project, *remote)
    shown = pados("goal_show", "goal", "show", added[1].split()[0], *project, *remote)
    others = [pados(f"{group}_list", group, "list", *project, *remote) for group in ("schedule", "research")]
    ctx.run.record("abilities_goals_schedules_and_research_answer", able[0] == 0 and "A3_REPORT" in able[1] and "Models: not known" not in able[1]
                   and added[0] == 0 and "DRAFT" in added[1] and "From the terminal" in listed[1] and "Done when: c" in shown[1]
                   and all(code == 0 for code, _ in others), abilities=able[1][-900:], others=[text[-120:] for _, text in others])
    # A checkout has no inventory of its own and refuses; an installation (it has a settings file) has a default place.
    settings = ctx.root / "installed.env"
    settings.write_text("", encoding="utf-8")
    installed = {"PADOS_CONFIG_FILE": str(settings)}
    refused = pados("machines_checkout", "machine", "list")
    machines = pados("machines", "machine", "list", **installed)
    records = pados("records", "storage", "records")
    written = pados("connectivity", "connectivity", "configure", "--wan", "1.1.1.1:443", **installed)  # written, never contacted
    after = pados("connectivity_show", "connectivity", "show", **installed)
    placed = (ctx.root / "home" / "data" / "local" / "connectivity.json").is_file()  # never in the source folder
    ctx.run.record("machines_connectivity_and_records_have_a_place", all(code == 0 for code, _ in (machines, records, written, after))
                   and placed and refused[0] == 2 and "PADOS_MACHINES_CONFIG_REQUIRED" in refused[1]
                   and "No machine is registered" in machines[1] and "CONNECTIVITY_NOT_OBSERVED" in after[1], records=records[1][:900])
    keys, person = pados("keys", "provider-key", "list"), pados("key_set", "provider-key", "set", "ENGINE_E2E_KEY", "--for", "https://api.example.com")
    ctx.run.record("a_key_needs_a_person_at_the_terminal", person[0] == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in person[1] and keys[0] == (0 if os.name == "nt" else 1),
                   reply=person[1][-200:])


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    env.update({"PADOS_PROVIDERS_SETUP": str(root / "runtime" / "local" / "providers.json"),  # what a checkout writes stays in this run
                "PADOS_HOME": str(root / "home"), "PADOS_PROJECT_CHECKS": str(root / "runtime" / "local" / "project-checks.json"),
                "PADOS_EXTENSIONS_DIR": str(root / "runtime" / "local" / "extensions")})
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port, f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_engine")
    try:
        browser = ctx.browser("Engine E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Engine E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        name = f"Engine {int(time.time())}"
        project_id, _ = work_e2e.new_project(browser, name)
        work = work_e2e.Work(browser, project_id)
        runner = kinds.Runner(ctx, browser, work)
        project_code(ctx, runner, project_id, name)
        reports(run, runner)
        commit_after_approval(ctx, browser, f"{name} commit")
        connection(ctx, control_value)
        commands(ctx, project_id)
        second, sha = work_e2e.new_project(browser, f"{name} plan")
        planned = work_e2e.Work(browser, second)
        planned.call("POST", f"/control/projects/{second}/documents", {"path": "guide.md", "content": product.FIXED_GUIDE, "replace": True,
                                                                       "expected_sha256": sha, "idempotency_key": product.key("web-doc")})
        long_plan(run, planned)
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def main(argv: list[str] | None = None) -> int:
    kinds.exercise = exercise
    return kinds.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
