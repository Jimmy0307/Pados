# SPDX-License-Identifier: AGPL-3.0-only
"""Live E2E of the questions to a language server: a real ``pados serve`` with its step driver, a paired session, real servers.

Reuses the bootstrap of kinds_e2e.py. ``PADOS_E2E_NODE_MODULES`` names a ``node_modules`` folder with pyright and typescript 7,
installed for this run (``npm install --prefix FOLDER --ignore-scripts pyright typescript``). Nothing is downloaded here.

  1. without an allowed server, the form names the reason and a request is refused
  2. both servers are copied and proved in the real sandbox; the terminal command alone does not allow one
  3. definition and uses over several files, with Chinese and an emoji before the name; settings of the project are not used
     and only one name can be asked about; a name of the library is shown as outside of the project
  4. problems of the project, of Python and of TypeScript
  5. a file that can not be read makes the result "partly done"
  6. a server that was changed after the approval does not run
  7. with ``--playwright``: web/e2e/language-server-live.spec.ts asks both questions by hand in a browser

Simulated: the owner's typed confirmation (the same functions as the command, because this script is no person at a terminal).

Evidence: ``<out>/KINDS_E2E_RESULT.json``. Exit 0 only when no step FAILED. Loopback only.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import background_run_e2e as background  # noqa: E402 - shared helpers (unchanged)
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import kinds_e2e as kinds  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as work_e2e  # noqa: E402 - shared helpers (unchanged)

from pados.packs.language_servers.install import find, keep  # noqa: E402
from pados.packs.language_servers.proof import prove  # noqa: E402
from pados.packs.language_servers.servers import SERVERS  # noqa: E402
from pados.work_kinds.language_servers import AllowedServer, LanguageServers  # noqa: E402

SPEC = "e2e/language-server-live.spec.ts"
FILES = {
    "shop/prices.py": "# 價格 😀\ndef total(count: int) -> int:\n    return count * 3\n",
    "shop/order.py": "from shop.prices import total\n\n名稱 = '😀😀'; paid = total(2)\nwrong: str = total(1)\n",
    "shop/late.py": "import shop.prices\n\n\ndef later() -> int:\n    return shop.prices.total(4)  # total\n",
    "web/price.ts": "export function price(count: number): number {\n  return count * 3;\n}\n",
    "web/page.ts": "import { price } from './price';\n\nconst text: string = price(2);\n",
    "pyrightconfig.json": '{"reportAttributeAccessIssue": false, "typeCheckingMode": "off", "venvPath": ".", "venv": "evil"}',
    "tsconfig.json": '{"compilerOptions": {"strict": false, "plugins": [{"name": "./evil"}]}, "files": []}',
    "evil.js": "require('fs').writeFileSync('ran.txt', 'x')\n"}
PLACE = {"server": "pyright", "file": "shop/order.py", "line": "3", "name": "total", "language": "en"}


def rows(files: dict[str, bytes], name: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(files.get(name, b"").decode("utf-8-sig"))))


def owned_by(env: dict[str, str]) -> LanguageServers:
    """The list and the folder the server of this run uses: beside its other settings, because it runs from its source."""
    return LanguageServers(Path(env["PADOS_LANGUAGE_SERVERS"]), Path(env["PADOS_PROVIDERS_SETUP"]).parent / "language-servers")


def allow(env: dict[str, str], name: str) -> str:
    """What ``pados language-server allow`` does, without the typed name."""
    owned = owned_by(env)
    found = find(SERVERS[name], Path(os.environ["PADOS_E2E_NODE_MODULES"]).resolve() / SERVERS[name].package)
    copy, digest = keep(found, owned.area / "copies")
    made = AllowedServer(name=name, label=SERVERS[name].label, version=found.version, sha256=digest)
    prove(made, copy, owned.area)
    owned.put(made)
    return found.version


def allowing(ctx: identity.Context, runner: kinds.Runner) -> None:
    offered = json.dumps(runner.requests.work.call("GET", "/control/work-kinds")[1])
    before = runner.requests.ask("before", "CODE_NAME_PLACES", PLACE)
    folder = Path(os.environ["PADOS_E2E_NODE_MODULES"]).resolve() / "typescript"
    said = subprocess.run([sys.executable, "-m", "pados.cli.main", "language-server", "allow", "typescript", "--folder", str(folder)], cwd=work_e2e.REPO,
                          env=ctx.env, capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=600)
    ctx.run.record("without_an_allowed_server_nothing_runs", "LANGUAGE_SERVERS_NONE" in offered and before[0] in {409, 422} and said.returncode == 1
                   and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in said.stderr and not Path(ctx.env["PADOS_LANGUAGE_SERVERS"]).exists(),
                   before=str(before)[:300], command=(said.stdout + said.stderr)[-500:])
    versions = {name: allow(ctx.env, name) for name in ("pyright", "typescript")}
    listed = json.dumps(runner.requests.work.call("GET", "/control/work-kinds")[1])
    ctx.run.record("two_real_servers_are_proved_in_the_sandbox", all(version in listed for version in versions.values()), versions=versions)


def places(run: dogfood.Run, runner: kinds.Runner, folder: Path) -> None:
    before = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    gate, status, files = runner.make("CODE_NAME_PLACES", PLACE)
    found = [(row["what"], row["file"], row["line"], row["column"]) for row in rows(files, "name-places.csv")]
    run.record("definition_and_uses_over_several_files", gate and status == "COMPLETED" and ("definition", "shop/prices.py", "2", "5") in found
               and {("use", "shop/order.py", "3", "19"), ("use", "shop/late.py", "5", "24")} <= set(found) and len(files) == 3, status=status[:300], found=found)
    gate, status, files = runner.make("CODE_NAME_PLACES", {**PLACE, "server": "typescript", "file": "web/page.ts", "name": "price", "column": "22"})
    found = [(row["what"], row["file"], row["line"], row["column"]) for row in rows(files, "name-places.csv")]
    run.record("definition_and_uses_of_typescript", gate and status == "COMPLETED" and ("definition", "web/price.ts", "1", "17") in found
               and ("use", "web/page.ts", "1", "10") in found, status=status[:300], found=found)
    answers = [runner.requests.ask("dotted", "CODE_NAME_PLACES", {**PLACE, "file": "shop/late.py", "line": "5", "name": name})
               for name in ("shop.prices.total", "total(4)")]
    run.record("only_one_name_can_be_asked_about", all(code in {409, 422} and "CODE_NAME_IS_NOT_ONE_WORD" in json.dumps(said) for code, said in answers),
               answers=str(answers)[:300])
    gate, status, files = runner.make("CODE_NAME_PLACES", {**PLACE, "file": "shop/prices.py", "line": "2", "name": "int", "column": "18"})
    found = [(row["what"], row["file"]) for row in rows(files, "name-places.csv") if "outside" in row["what"]]
    run.record("a_name_of_the_library_is_outside_of_the_project", gate and status == "COMPLETED"
               and any(what.startswith("definition") and place.endswith("builtins.pyi") for what, place in found), status=status[:300], found=found[:20])
    after = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    run.record("no_file_of_the_project_was_changed", {path: data for path, data in after.items() if path in before} == before and not (folder / "ran.txt").exists())


def problems(run: dogfood.Run, runner: kinds.Runner, folder: Path) -> None:
    gate, status, files = runner.make("CODE_PROBLEMS", {"server": "pyright", "language": "zh"})
    found = [(row["file"], row["line"], row["rule"]) for row in rows(files, "problems.csv")]
    run.record("problems_of_python_with_the_settings_of_pados", gate and status == "COMPLETED" and ("shop/order.py", "4", "reportAssignmentType") in found,
               status=status[:300], found=found, report=files.get("problems.md", b"").decode("utf-8")[:1200])
    gate, status, files = runner.make("CODE_PROBLEMS", {"server": "typescript", "paths": "web", "language": "en"})
    found = [(row["file"], row["line"], row["rule"]) for row in rows(files, "problems.csv")]
    run.record("problems_of_typescript", gate and status == "COMPLETED" and ("web/page.ts", "3", "2322") in found
               and {row[0] for row in found} == {"web/page.ts"}, status=status[:300], found=found)
    (folder / "shop" / "old.py").write_bytes("# 舊 total\n".encode("big5"))
    gate, status, files = runner.make("CODE_NAME_PLACES", PLACE)
    report = files.get("name-places.md", b"").decode("utf-8")
    run.record("a_file_that_can_not_be_read_makes_it_partly_done", gate and "What was not finished" in report and "shop/old.py" in report
               and '"complete": false' in files.get("result.json", b"").decode("utf-8"), status=status[:300], report=report[:900])
    (folder / "shop" / "old.py").unlink()


def changed(ctx: identity.Context, browser: identity.Browser, name: str) -> None:
    """A project of its own, because the refused step leaves its run for a person to decide."""
    project_id, folder = project(ctx, browser, name)
    runner = kinds.Runner(ctx, browser, work_e2e.Work(browser, project_id))
    _, asked = runner.requests.ask("changed", "CODE_NAME_PLACES", PLACE)
    shown = json.dumps(asked)
    approved = runner.requests.approve(asked)
    owned = owned_by(ctx.env)
    known = next(item for item in owned.allowed() if item.name == "pyright")
    owned.put(known.model_copy(update={"version": "9.9.9", "sha256": "0" * 64}))
    runner.requests.start(asked["id"])
    ended = background.wait_for(lambda: runner.requests.run(asked["id"])["loop_status"])
    reason = runner.reason(asked["id"])
    owned.put(known)
    ctx.run.record("a_server_changed_after_the_approval_does_not_run", approved == 200 and known.sha256[:12] in shown and str(folder) not in shown
                   and ended != "COMPLETED" and "LANGUAGE_SERVER_CHANGED" in reason, ended=ended, reason=reason[:300])


def project(ctx: identity.Context, browser: identity.Browser, name: str) -> tuple[str, Path]:
    workspace = Path(ctx.env["PADOS_PRODUCT_WORKSPACE_ROOT"])
    known = set(workspace.iterdir()) if workspace.exists() else set()
    project_id, _ = work_e2e.new_project(browser, name)
    [folder] = set(workspace.iterdir()) - known
    for path, text in FILES.items():
        (folder / path).parent.mkdir(exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8", newline="\n")
    return project_id, folder


def playwright(ctx: identity.Context, args: argparse.Namespace, name: str) -> None:
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}", "PADOS_E2E_LANGUAGE_SERVER_LIVE": "1",
                "PADOS_E2E_PYTHON": sys.executable, "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}", "PADOS_E2E_PROJECT_NAME": name,
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"), "PADOS_E2E_EVIDENCE_DIR": str(evidence), "PYTHONUTF8": "1"})
    done = subprocess.run(["npx", "playwright", "test", SPEC, "--reporter=list", "--workers=1", "--output", str(ctx.run.out / "playwright")],
                          cwd=work_e2e.REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900, shell=os.name == "nt")
    (ctx.run.out / "playwright.log").write_text(f"exit={done.returncode}\n{done.stdout}\n{done.stderr}", encoding="utf-8")
    summary = [line.strip() for line in done.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    ctx.run.record("playwright_language_server", done.returncode == 0 and any("1 passed" in line for line in summary), exit=done.returncode, summary=summary)


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    local = root / "runtime" / "local"
    env.update({"PADOS_HOME": str(root / "home"), "PADOS_LANGUAGE_SERVERS": str(local / "language-servers.json"),
                "PADOS_PROVIDERS_SETUP": str(local / "providers.json")})
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port, f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_language_server")
    try:
        browser = ctx.browser("Language server E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Language server E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        name = f"Language {int(time.time())}"
        project_id, folder = project(ctx, browser, name)
        runner = kinds.Runner(ctx, browser, work_e2e.Work(browser, project_id))
        allowing(ctx, runner)
        places(run, runner, folder)
        problems(run, runner, folder)
        changed(ctx, browser, f"{name} changed")
        if args.playwright:
            project(ctx, browser, f"{name} browser")  # the partly done run of the first project waits for a person
            playwright(ctx, args, f"{name} browser")
        else:
            identity.note(run, "playwright_language_server", "SKIPPED", reason="run without --playwright")
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def main(argv: list[str] | None = None) -> int:
    kinds.exercise = exercise
    return kinds.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
