# SPDX-License-Identifier: AGPL-3.0-only
"""One continuous acceptance run of the INSTALLED product: one installation, one project, from install to restore.

Nothing is taken from another run and nothing of this checkout serves a request: the npm tarballs are installed offline
into an empty prefix, and every step uses that ``pados`` command or its HTTP API with one paired browser session.

  install -> initialize -> pair -> project -> import documents -> goal -> tasks -> dependency -> model -> AI chat -> plan
  -> approve -> execute -> verify -> evidence -> ResultCandidate -> step-up -> restart -> encrypted backup -> restore
  -> the restored installation answers with the same goal, evidence, documents, conversation and acceptance -> uninstall

Stated limits, also in the result: the step-up device is a software authenticator (never a physical one); the model's
authorization is a test fixture of this disposable installation, never an owner's decision; its measurement
(``pados model measure``) was made before on this computer. Loopback only.

Evidence: ``<out>/CONTINUOUS_E2E_RESULT.json``. Exit 0 only when every step passed. The first failure ends the run.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chat_e2e as chatting  # noqa: E402 - shared helpers (unchanged)
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import installation  # noqa: E402 - shared helpers
import knowledge_e2e as knowing  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import model_place  # noqa: E402 - where the model ran
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as working  # noqa: E402 - shared helpers (unchanged)

CONTRACT = "pados.continuous-e2e.v1"
WINDOWS = os.name == "nt"
PROJECT = "連續驗收專案"
SUFFIX = "restored"
QUESTION = "Who is responsible for the stock count, and how many wrong labels were found? Cite the source."
AUTHORIZE = """import sys
from pathlib import Path
from pados.install.envfile import bootstrap
bootstrap(Path(sys.argv[1]))
from pados.cli.model import authorize_model
from pados.config import get_settings
authorize_model(get_settings(), sys.argv[2], (sys.argv[3],))
"""


class StepFailed(RuntimeError):
    """A later step would only repeat the failure of this one."""


class Installed:
    """One installation: its command, its home and its environment (no PADOS setting of this checkout)."""

    def __init__(self, run: dogfood.Run, prefix: Path, home: Path) -> None:
        self.run, self.home = run, home
        modules = prefix / ("node_modules" if WINDOWS else "lib/node_modules")
        self.script = modules / "@pados-ai" / "cli" / "bin" / "pados.js"
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("PADOS_", "PYTHON"))},
                    "PADOS_HOME": str(home), "PYTHONUTF8": "1"}

    def pados(self, log: str, *words: str, check: bool = True) -> tuple[int, Any]:
        done = subprocess.run(["node", str(self.script), *words], cwd=self.home.parent, env=self.env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=1800, stdin=subprocess.DEVNULL)
        (self.run.out / f"{log}.log").write_text(f"$ pados {' '.join(words)}\nexit={done.returncode}\n--- stdout\n{done.stdout}\n"
                                                 f"--- stderr\n{done.stderr}", encoding="utf-8")
        if check and done.returncode != 0:
            raise StepFailed(f"pados {words[0]} ended with {done.returncode}; see {log}.log")
        with contextlib.suppress(ValueError):
            return done.returncode, json.JSONDecoder().raw_decode(done.stdout[done.stdout.index("{"):])[0]
        return done.returncode, {}

    def python(self, log: str, code: str, *words: str) -> None:
        current = json.loads((self.home / "runtime" / "current.json").read_text(encoding="utf-8"))["version"]
        root = self.home / "runtime" / current
        manifest = json.loads((root / "app" / "runtime-manifest.json").read_text(encoding="utf-8"))
        self.run.command(log, [str(root / manifest["python_executable"]), "-X", "utf8", "-B", "-c", code, *words],
                         {**self.env, "PYTHONPATH": str(root / "app" / "src")})

    def configure(self, **values: str) -> None:
        """The operator edits ``config/pados.env``, as the guides say."""
        installation.configure(self.home, values)

    def program_files(self) -> dict[str, str]:
        """The SHA-256 of every file of the installed version: using PADOS must not change, add or remove any."""
        current = json.loads((self.home / "runtime" / "current.json").read_text(encoding="utf-8"))["version"]
        root = self.home / "runtime" / current
        return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(root.rglob("*"))
                if path.is_file() and path.name != ".installed"}  # that marker holds the time of one installation


class Journey:
    """What the steps hand to each other: one project, one goal, one run, one candidate."""

    def __init__(self, args: argparse.Namespace, run: dogfood.Run, root: Path) -> None:
        self.args, self.run, self.root = args, run, root
        self.prefix = Path(getattr(args, "prefix", None) or root / "prefix")
        self.app = Installed(run, self.prefix, root / "home")
        self.ctx: identity.Context
        self.browser: identity.Browser
        self.facts: dict[str, Any] = {}

    def must(self, name: str, passed: bool, **detail: Any) -> None:
        if not self.run.record(name, passed, **detail):
            raise StepFailed(name)

    def restart(self, name: str) -> None:
        self.app.pados(f"down_{name}", "down", "--json")
        self.app.pados(f"up_{name}", "up", "--json")

    # --- install and initialize -------------------------------------------------------------------------------------

    def install(self) -> None:
        packages = sorted(self.args.tarballs.glob("pados-ai-*.tgz"))
        chosen = [p for p in packages if "cli" in p.name or identity_platform() in p.name]
        digests = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in chosen}
        if self.app.script.is_file():  # --prefix: scenarios.py has installed these packages
            other, compared = not_from(chosen, self.app.script.parents[2])
            self.must("01_installed_offline_from_the_packages", len(chosen) == 2 and compared > 0 and not other, packages=digests,
                      installed_by="scenarios.py", files_compared=compared, other=other[:20])
            return
        done = self.run.command("npm_install", ["npm.cmd" if WINDOWS else "npm", "install", "-g", "--prefix", str(self.root / "prefix"),
                                                "--offline", "--no-audit", "--no-fund", *map(str, chosen)], dict(os.environ))
        self.must("01_installed_offline_from_the_packages", done.returncode == 0 and self.app.script.is_file(),
                  packages=digests)

    def initialize(self) -> None:
        port = self.args.api_port
        _, report = self.app.pados(
            "init", "init", "--non-interactive", "--storage", "LIGHTWEIGHT", "--db-host", "127.0.0.1", "--db-port",
            str(self.args.pg_port), "--db-user", "pados", "--db-name", "pados_continuous", "--db-password-ref",
            "secretref://libpq/passfile", "--api-port", str(port), "--create-databases", "--browser-pairing", "--json")
        self.facts["program"] = self.app.program_files()
        up, _ = self.app.pados("up_first", "up", "--json")
        doctor, health = self.app.pados("doctor", "doctor", "--json", check=False)
        self.must("02_initialized_and_started", report["database"]["status"] == "CURRENT" and up == 0
                  and health.get("status") in {"PASS", "WARNING"} and doctor == 0, database=report["database"]["status"], doctor=health.get("status"),
                  doctor_exit=doctor)

    def pair(self) -> None:
        control = (self.app.home / "config" / "control.token").read_text(encoding="utf-8").strip()
        port = self.args.api_port
        self.ctx = identity.Context(self.run, self.app.env, self.root, identity.Http(port), port, f"http://127.0.0.1:{port}", control)
        self.ctx.remember("control", control)
        _, minted = self.app.pados("device_pair", "device", "pair", "--json", "--label", "Continuous E2E")
        self.ctx.remember("code", str(minted["pairing_code"]))
        (self.run.out / "device_pair.log").unlink()  # it holds the one-time code
        self.browser = self.ctx.browser("Continuous E2E")
        alone = self.browser.send("GET", "/control/projects").status
        paired = self.ctx.pair(self.browser, str(minted["pairing_code"])).status
        self.must("03_browser_paired", alone in {401, 403} and paired == 200
                  and self.browser.send("GET", "/control/projects").status == 200, before_pairing=alone, pairing=paired)

    # --- project, documents, goal ------------------------------------------------------------------------------------

    def project(self) -> None:
        self.project_id, self.guide_sha = working.new_project(self.browser, PROJECT)
        api = product.Product(identity.SessionApi(self.browser))
        docs = f"/control/projects/{self.project_id}/documents"
        fixed, _ = api.call("POST", docs, {"path": "guide.md", "content": product.FIXED_GUIDE, "replace": True,
                                           "expected_sha256": self.guide_sha, "idempotency_key": product.key("web-doc")})
        plan, _ = api.call("POST", docs, {"path": "plan.md", "content": chatting.DOCUMENT, "idempotency_key": product.key("web-doc")})
        self.must("04_project_created", (fixed, plan) == (200, 200), project_id=self.project_id)

    def documents(self) -> None:
        self.knowledge = knowing.Knowledge(self.ctx, self.browser, self.project_id)
        state = self.knowledge.call("GET")[1]["knowledge"]
        self.words, seen = {}, {}
        for name, (data, word, kind) in knowing.documents().items():
            job = self.knowledge.finished(self.knowledge.upload(name, data))
            hit = next((item for item in self.knowledge.search(word)["results"] if word in item["quote"]), {})
            seen[name] = {"job": job["status"], "anchor": hit.get("anchor_label"), "ok": bool(hit) and hit["anchor"]["kind"] == kind}
            self.words[word] = hit.get("evidence_id")
        self.must("05_documents_imported_and_found", state["state"] == "READY" and all(item["ok"] for item in seen.values()),
                  files=seen, embedding=state["embedding"])

    def goal(self) -> None:
        self.work = working.Work(self.browser, self.project_id)
        created = self.work.create("使用手冊沒有壞連結")
        first, second = self.work.add("檢查所有連結"), self.work.add("發布前再檢查一次")
        self.must("06_goal_and_tasks_created", created == 200 and len(self.work.page["tasks"]) == 2, goal_id=self.work.goal_id)
        linked = self.work.post(f"tasks/{second['id']}/dependencies", {"depends_on_id": first["id"]})
        cycle = self.work.post(f"tasks/{first['id']}/dependencies", {"depends_on_id": second["id"]})
        self.must("07_dependency_set_and_cycle_refused", linked == (200, None) and cycle == (409, "TASK_DEPENDENCY_CYCLE")
                  and self.work.task("發布前再檢查一次")["state"] == "BLOCKED", cycle=cycle)

    # --- model and chat ----------------------------------------------------------------------------------------------

    def model(self) -> None:
        profile = json.loads(self.args.profile.read_text(encoding="utf-8"))["profile"]
        artifact = profile["artifact"]
        self.model_ref = f"{artifact['runtime_family']}/{artifact['artifact_ref']}@{artifact['manifest_digest']}"
        self.app.pados("model_register", "model", "register", str(self.args.profile.resolve()), "--profile-id", profile["profile_id"])
        self.chat = chatting.Chat(self.browser, self.args.api_port, self.project_id, self.model_ref)
        self.restart("model_registered")
        before = self.chat.usable()
        refused, why = self.chat.ask(self.chat.conversation("Too early"), "Hello?")
        self.app.python("model_authorize_fixture", AUTHORIZE, str(self.app.home), self.model_ref, self.project_id)
        self.restart("model_authorized")
        self.must("08_model_registered_then_authorized", not before and refused == 409
                  and why["error"]["code"] == "MODEL_NOT_AUTHORIZED" and self.chat.usable(),
                  model=self.model_ref, authorized_by="TEST_FIXTURE_IN_DISPOSABLE_INSTALLATION")

    def talk(self) -> None:
        watch = model_place.Watch(self.app.env, json.loads(self.args.profile.read_text(encoding="utf-8"))["profile"])
        self.conversation = self.chat.conversation("Stock count")
        status, asked = self.chat.ask(self.conversation, QUESTION, ("plan.md",))
        seen = self.chat.follow(asked["message"]["id"]) if status == 200 else {"message": None, "pieces": 0, "text": ""}
        done = seen["message"] or {"content": "", "citations": [], "state": None, "usage": {}, "label": None}
        self.must("09_ai_chat_answers_from_the_document", done["state"] == "COMPLETE" and "Tanaka" in done["content"]
                  and "37" in done["content"] and any(item["status"] == "GIVEN" for item in done["citations"])
                  and done["label"] == "UNVERIFIED_MODEL_OUTPUT" and done["usage"]["output_basis"] == "MEASURED",
                  http=status, answer=done["content"], usage=done["usage"], pieces=seen["pieces"])
        self.answer = done["content"]
        if not watch.record(self.run, self.chat.call("GET", "/control/models")[1]["models"]):
            raise StepFailed(model_place.STEP)

    # --- plan, approval, execution, evidence -------------------------------------------------------------------------

    def plan(self) -> None:
        self.work.read()
        self.work.post("confirm", {"expected_hash": self.work.page["goal"]["content_hash"]})
        submitted = self.work.submit()
        plan = self.work.plan()
        early = self.work.post(f"plans/{plan['id']}/start")
        self.must("10_plan_submitted_and_not_startable", submitted == (200, None) and early[1] == "PLAN_NOT_APPROVED",
                  steps=[step.get("title") for step in plan["steps"]], early=early)
        approved = self.work.approve()
        self.must("11_plan_approved_by_the_paired_person", approved == 200 and self.work.plan()["state"] == "APPROVED")

    def execute(self) -> None:
        started = self.work.post(f"plans/{self.work.plan()['id']}/start")
        status = working.finish(self.work)
        self.loop_id = self.work.plan()["loop_id"]
        self.must("12_executed", started == (200, None) and status == "COMPLETED", status=status, loop_id=self.loop_id)
        self.evidence = self.work.api.evidence(self.loop_id)
        self.receipts = dogfood.evidence_of(identity.SessionApi(self.browser), self.loop_id)
        self.must("13_verified_with_evidence", self.evidence["integrity"] == "VERIFIED" and self.evidence["digests_ok"]
                  and self.evidence["report"].get("broken") == [] and all(r["status"] == "SUCCEEDED" for r in self.receipts),
                  report=self.evidence["report"], receipts=self.receipts)

    def candidate(self) -> None:
        http, submitted = self.work.call("POST", f"/control/loops/{self.loop_id}/result-candidate", {})
        candidate = (submitted or {}).get("candidate", {})
        self.candidate_id = str(candidate.get("candidate_id"))
        self.must("14_result_candidate_waits_for_a_person", http == 200 and candidate.get("verification_status") == "PASSED"
                  and candidate.get("decision_status") == "WAITING_APPROVAL", http=http, candidate=candidate)

    def step_up(self) -> None:
        operator = dogfood.RemoteOperator(self.root, self.project_id)
        self.app.configure(PADOS_REMOTE_CONFIG=str(operator.write_config()))
        self.restart("remote_configured")
        self.remote = dogfood.RemoteClient(self.args.api_port, operator)
        enrolled = self.remote.enroll()
        operator.write_config(enrolled["descriptor"])  # the operator edits the file; the API never does
        self.restart("device_enrolled")
        accepted = self.remote.accept(self.candidate_id)
        self.must("15_accepted_with_a_step_up", accepted["without_proof_http"] in {403, 422} and accepted["decision_http"] == 200
                  and accepted["outcome"] == "COMMITTED" and accepted["presence_method"] == "WEBAUTHN_USER_VERIFICATION"
                  and accepted["replay_http"] in {403, 409, 422}, authenticator="SOFTWARE, not a physical device",
                  without_proof=accepted["without_proof_http"], outcome=accepted["outcome"], replay=accepted["replay_http"])

    # --- persistence, backup, restore --------------------------------------------------------------------------------

    def remembered(self, name: str, *, model: bool = True) -> None:
        """The same question to any installation that claims to hold this journey."""
        now, work = self.work.read(), self.work
        loop = work.call("GET", f"/control/loops/{self.loop_id}")[1]["loop"]
        graph = self.remote.graph_status(self.candidate_id)
        messages = self.chat.call("GET", f"/control/chat/conversations/{self.conversation}")[1].get("messages", [])
        found = {word: any(word in item["quote"] for item in self.knowledge.search(word)["results"]) for word in self.words}
        checks = {
            "goal_tasks_and_plan": [now[key] for key in ("goal", "tasks", "plans")] == self.facts["work"],
            "run_completed": loop["status"] == "COMPLETED",
            "evidence_unchanged": dogfood.evidence_of(identity.SessionApi(self.browser), self.loop_id) == self.receipts
            and work.api.evidence(self.loop_id)["integrity"] == "VERIFIED",
            "acceptance_kept": graph["decision"] == graph["semantic"] == "ACCEPTED",
            "conversation_kept": any(item.get("content") == self.answer for item in messages),
            "documents_found": all(found.values()),
            # A model is authorized for one computer: a restart keeps that, a restored installation asks again.
            "model_authorization": self.chat.usable() is model}
        self.must(name, all(checks.values()), checks=checks)

    def persists(self) -> None:
        now = self.work.read()
        self.facts["work"] = [now[key] for key in ("goal", "tasks", "plans")]
        self.restart("persistence")
        self.remembered("16_everything_survives_a_restart")

    def backup(self) -> None:
        self.key = self.root / "passphrase.txt"
        self.key.write_text(secrets.token_urlsafe(24), encoding="utf-8")
        self.ctx.remember("control", self.key.read_text(encoding="utf-8"))  # the leak scan then looks for it as well
        self.sealed = self.root / "backup" / "journey.padosbak"
        self.sealed.parent.mkdir()
        common = ("--passphrase-file", str(self.key), "--pg-bin", str(self.args.pg_bin), "--json")
        running, refused = self.app.pados("backup_while_running", "backup", "--to", str(self.sealed), "--encrypt", *common, check=False)
        self.app.pados("down_backup", "down", "--json")
        code, _ = self.app.pados("backup", "backup", "--to", str(self.sealed), "--encrypt", *common, check=False)
        self.must("17_encrypted_backup_made", running != 0 and refused.get("code") == "SERVICES_RUNNING" and code == 0
                  and self.sealed.is_file() and is_sealed(self.sealed), refused_while_running=refused.get("code"), exit=code,
                  bytes=self.sealed.stat().st_size if self.sealed.is_file() else 0)

    def restore(self) -> None:
        """Into a second, new installation: other databases, other files, other sign-ins."""
        files, first = self.root / "restored-files", self.app
        self.app = Installed(self.run, self.prefix, self.root / "home-restored")
        self.app.pados("init_restored", "init", "--non-interactive", "--storage", "LIGHTWEIGHT", "--db-host", "127.0.0.1",
                       "--db-port", str(self.args.pg_port), "--db-user", "pados", "--db-name", "pados_continuous",
                       "--db-password-ref", "secretref://libpq/passfile", "--api-port", str(self.args.api_port),
                       "--skip-database", "--browser-pairing", "--json")
        code, report = self.app.pados("restore", "restore", "--from", str(self.sealed), "--suffix", SUFFIX, "--files-to",
                                      str(files), "--passphrase-file", str(self.key), "--pg-bin", str(self.args.pg_bin),
                                      "--json", check=False)
        self.key.unlink()
        self.must("18_restored_beside_the_original", code == 0 and files.is_dir(), exit=code, status=report.get("status"),
                  folders=sorted(p.relative_to(files).as_posix() for p in files.glob("*/*")))
        self.adopt(report["settings"], first)
        self.remembered("19_the_restored_installation_knows_everything", model=False)
        self.works_on()
        self.looks_right()
        self.app.pados("down_restored", "down", "--json")

    def adopt(self, settings: dict[str, str], first: Installed) -> None:
        """Use what was restored with the settings that ``pados restore`` prints, and pair again."""
        self.facts["program_after"] = first.program_files()
        first.home.rename(first.home.with_name("home-of-another-computer"))  # nothing may be read from the old place
        old = first.home.with_name("home-of-another-computer") / "config" / "pados.env"
        remote = next(line for line in old.read_text(encoding="utf-8").splitlines() if line.startswith("PADOS_REMOTE_CONFIG="))
        self.app.configure(**settings, PADOS_REMOTE_CONFIG=remote.split("=", 1)[1])
        self.app.pados("up_restored", "up", "--json")
        old_session = self.browser.send("GET", "/control/projects").status
        _, minted = self.app.pados("device_pair_restored", "device", "pair", "--json", "--label", "Restored")
        (self.run.out / "device_pair_restored.log").unlink()  # it holds the one-time code
        self.ctx.remember("code", str(minted["pairing_code"]))
        again = self.ctx.pair(self.browser, str(minted["pairing_code"])).status
        self.must("18b_old_sign_ins_are_not_restored", old_session in {401, 403} and again == 200, old_session=old_session)

    def works_on(self) -> None:
        """The restored project is not a museum piece: a document changes and a new check runs on it."""
        api, docs = self.work.api, f"/control/projects/{self.project_id}/documents"
        listed = sorted(item["path"] for item in api.call("GET", docs)[1]["documents"])
        written, _ = api.call("POST", docs, {"path": "after.md", "content": "Back to the [guide](guide.md).\n",
                                             "idempotency_key": product.key("web-doc")})
        check = api.check(self.project_id, "還原後再檢查", "還原後檢查所有 Markdown 連結。")
        self.must("19b_work_goes_on_in_the_restored_project", listed == ["README.md", "guide.md", "plan.md"] and written == 200
                  and check["final_status"] == "COMPLETED", documents=listed, http=written, status=check["final_status"])

    def looks_right(self) -> None:
        """A real browser pairs with the installed pages and opens every one of them, wide and phone sized."""
        _, minted = self.app.pados("device_pair_walk", "device", "pair", "--json", "--label", "Walk")
        (self.run.out / "device_pair_walk.log").unlink()  # it holds the one-time code
        code = str(minted["pairing_code"])
        self.ctx.remember("code", code)
        done = subprocess.run(["node", str(Path(__file__).with_name("installed_ui_walk.mjs"))], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=900, env={
                                  **self.app.env, "PADOS_WALK_URL": f"http://127.0.0.1:{self.args.api_port}",
                                  "PADOS_WALK_CODE": code, "PADOS_WALK_TEXT": PROJECT,
                                  "PADOS_WALK_OUT": str(self.run.out / "installed-pages")})
        seen = json.loads(done.stdout) if done.stdout.startswith("{") else {"problems": [done.stderr[-400:]]}
        self.must("19c_every_installed_page_opens_in_a_real_browser", done.returncode == 0, **seen)

    def leave(self) -> None:
        before, homes = self.facts["program"], (self.facts["program_after"], self.app.program_files())
        changed = sorted({name for after in homes for name in before.keys() | after.keys() if before.get(name) != after.get(name)})
        _, plan = self.app.pados("uninstall", "uninstall", "--apply", "--json")
        kept = (self.app.home / "data").is_dir() and any((self.app.home / "data").rglob("*"))
        self.must("20_program_unchanged_and_uninstall_keeps_the_data", not changed and kept
                  and not (self.app.home / "runtime").exists(), program_files=len(before), changed=changed[:20], kept=plan.get("keep"))


def identity_platform() -> str:
    return "win32-x64" if WINDOWS else "linux-x64"


def not_from(packages: list[Path], modules: Path) -> tuple[list[str], int]:
    """The files of the npm packages that are not installed as they are in them, and how many were compared."""
    other, compared = [], 0
    for path in packages:
        with tarfile.open(path, "r:gz") as package:
            manifest = package.extractfile("package/package.json")
            folder = modules / str(json.loads(manifest.read())["name"]).rpartition("/")[2] if manifest else modules
            for item in package:
                content, installed = package.extractfile(item), folder / item.name.partition("/")[2]
                if content is None:
                    continue
                compared += 1
                if not installed.is_file() or installed.read_bytes() != content.read():
                    other.append(f"{folder.name}/{item.name}")
    return other, compared


PLAIN = (b"PGDMP", b"pados.env", b"PADOS_DB_NAME", b"plan.md", b"PK\x03\x04")


def is_sealed(path: Path) -> bool:
    """The file says that it is an encrypted backup of PADOS, and nothing of what it holds can be read in it."""
    data = path.read_bytes()
    return data.startswith(b"PADOSBK1") and len(data) > 100_000 and not any(word in data for word in PLAIN[:-1]) and PLAIN[-1] not in data[:4096]


def leaks(journey: Journey) -> None:
    ctx, run = journey.ctx, journey.run
    known = {value for values in ctx.secrets_seen.values() for value in values if value}
    logs = [p for home in ("home-of-another-computer", "home-restored") for p in (journey.root / home / "logs").glob("*") if p.is_file()]
    for path in logs:
        shutil.copy2(path, run.out / f"{path.parents[1].name}-{path.name}")
    files = [p for p in run.out.rglob("*") if p.is_file()]
    found = sorted({p.name for p in files for value in known if value in p.read_text("utf-8", "replace")})
    run.record("21_no_secret_in_logs_or_evidence", bool(logs) and not found, files=len(files), server_logs=len(logs), found=found)


def exercise(journey: Journey) -> None:
    for step in (journey.install, journey.initialize, journey.pair, journey.project, journey.documents, journey.goal, journey.model,
                 journey.talk, journey.plan, journey.execute, journey.candidate, journey.step_up, journey.persists, journey.backup,
                 journey.restore, journey.leave):
        step()
    leaks(journey)


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tarballs", type=Path, required=True, help="directory of the npm packages (packages/scripts/pack.js)")
    parser.add_argument("--prefix", type=Path, help="npm prefix where the packages are installed already")
    parser.add_argument("--profile", type=Path, required=True, help="MODEL_CAPABILITY_PROFILE.json of this computer")
    parser.add_argument("--pg-bin", type=Path, required=True, help="PostgreSQL bin dir: start a private loopback cluster")
    parser.add_argument("--pg-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--api-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--keep", action="store_true", help="keep the installation for inspection")
    args = parser.parse_args(argv)
    args.pg_port, args.api_port = args.pg_port or identity.free_port(), args.api_port or identity.free_port()
    return args


def report(args: argparse.Namespace, run: dogfood.Run, started: float) -> bool:
    passed = bool(run.steps) and all(step["status"] == "PASS" for step in run.steps) and run.steps[-1]["step"].startswith("21_")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=dogfood.REPO, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=dogfood.REPO, capture_output=True, text=True).stdout.strip()
    (run.out / "CONTINUOUS_E2E_RESULT.json").write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": head, "clean_checkout": not dirty,
        "continuous": True, "platform": platform.platform(), "seconds": int(time.time() - started),
        "finished": datetime.now(UTC).isoformat(), "limits": {
            "step_up": "SOFTWARE_AUTHENTICATOR", "model_authorization": "TEST_FIXTURE", "model_measurement": "MADE_EARLIER"},
        "steps": run.steps}, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    print(f"CONTINUOUS E2E {'PASS' if passed else 'FAIL'} ({len(run.steps)} steps)", flush=True)
    return passed


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-continuous-"))
    cluster = dogfood.Cluster(args.pg_bin, root, args.pg_port)
    journey, started = Journey(args, run, root), time.time()
    try:
        cluster.start()
        exercise(journey)
    except StepFailed as exc:
        print(f"stopped: {exc}", flush=True)
        run.steps.append({"step": "stopped", "status": "FAIL", "detail": {"reason": str(exc)}})
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("unexpected_failure", False, error=re.sub(r"\s+", " ", f"{type(exc).__name__}: {exc}")[:800])
    finally:
        with contextlib.suppress(Exception):
            journey.app.pados("down_last", "down", "--json", check=False)
        cluster.stop()
        if args.keep:
            print(f"kept: {root}", flush=True)
        else:
            shutil.rmtree(root, ignore_errors=True)
    return 0 if report(args, run, started) else 1


if __name__ == "__main__":
    raise SystemExit(main())
