# SPDX-License-Identifier: AGPL-3.0-only
"""From an empty home to a second accepted result, with the INSTALLED product and a real browser.

  install -> init -> up -> pair at localhost -> a check runs -> no key: the page says so -> register a key -> confirm it
  at the terminal -> accept in the Control Center -> confirm the proposed memory -> Remote console with the same key ->
  restart -> a second result accepted. A second key is refused at the terminal and approved with the first one.

No remote configuration, no file written by hand. Attacks on the running server are tried on the way.

Stated limits, also in the result: the key is Chromium's SOFTWARE authenticator, never Windows Hello or a physical key;
the terminal is simulated: this script puts the code from the page where a person types it. Loopback only.

Evidence: ``<out>/ACCEPT_E2E_RESULT.json``. Exit 0 only when every step passed; the first failure ends the run.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import continuous_e2e as continuous  # noqa: E402 - shared helpers (unchanged)
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as working  # noqa: E402 - shared helpers (unchanged)

CONTRACT = "pados.accept-e2e.v1"
WINDOWS = continuous.WINDOWS
# A command of the installed PADOS with a person at the terminal, who answers the prompt with the second word.
TERMINAL = """import sys
from pathlib import Path
from pados.install.envfile import bootstrap
bootstrap(Path(sys.argv[1]))
from pados.identity import person
person._at_terminal = lambda: True
person._typed = lambda _prompt: sys.argv[2]
from pados.cli.main import app
app(sys.argv[3:])
"""


class Chromium:
    def __init__(self, out: Path, port: int, env: dict[str, str]) -> None:
        self.process = subprocess.Popen(
            ["node", str(Path(__file__).with_name("accept_browser.mjs"))], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", env={**env, "PADOS_WALK_PORT": str(port), "PADOS_WALK_OUT": str(out / "pages")})

    def do(self, name: str, **values: Any) -> dict[str, Any]:
        assert self.process.stdin is not None and self.process.stdout is not None
        self.process.stdin.write(json.dumps({"do": name, **values}) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        return dict(json.loads(line)) if line else {"ok": False, "error": "the browser ended"}

    def stop(self) -> None:
        with contextlib.suppress(OSError, ValueError, subprocess.TimeoutExpired):
            self.process.communicate(json.dumps({"do": "stop"}) + "\n", timeout=30)
        if self.process.poll() is None:
            self.process.kill()


class Journey(continuous.Journey):
    chromium: Chromium

    def begin(self) -> None:
        self.install()
        port = self.args.api_port
        _, report = self.app.pados(
            "init", "init", "--non-interactive", "--storage", "LIGHTWEIGHT", "--db-host", "127.0.0.1", "--db-port",
            str(self.args.pg_port), "--db-user", "pados", "--db-name", "pados_accept", "--db-password-ref",
            "secretref://libpq/passfile", "--api-port", str(port), "--create-databases", "--browser-pairing", "--json")
        _, started = self.app.pados("up_first", "up", "--json")
        config = (self.app.home / "config" / "pados.env").read_text(encoding="utf-8")
        self.must("02_initialized_and_started_at_localhost", report["database"]["status"] == "CURRENT"
                  and started["ui"] == f"http://localhost:{port}/ui/operator.html" and "REMOTE" not in config, ui=started["ui"])
        self.pair()
        self.chromium = Chromium(self.run.out, port, self.app.env)
        number = self.page_paired("127.0.0.1")
        self.must("04_the_number_address_says_why", number.get("block") == "LOCALHOST"
                  and str(number.get("link", "")).startswith(f"http://localhost:{port}/ui/operator.html"), **number)
        self.must("05_browser_paired_at_localhost", self.page_paired("localhost").get("block", "") is None)

    def page_paired(self, host: str) -> dict[str, Any]:
        _, minted = self.app.pados("device_pair_page", "device", "pair", "--json", "--label", "Accept E2E")
        (self.run.out / "device_pair_page.log").unlink()  # it holds the one-time code
        self.ctx.remember("code", str(minted["pairing_code"]))
        return self.chromium.do("pair", host=host, code=str(minted["pairing_code"]))

    def check(self, name: str, title: str) -> str:
        """One request, planned, approved, executed and verified by the paired session; its result waits."""
        api = product.Product(identity.SessionApi(self.browser))
        done = api.check(self.project_id, title, "檢查所有 Markdown 連結。")
        evidence = api.evidence(done["loop_id"])
        http, submitted = api.call("POST", f"/control/loops/{done['loop_id']}/result-candidate", {})
        candidate = submitted.get("candidate", {})
        self.loop_id, self.candidate_id = done["loop_id"], str(candidate.get("candidate_id"))
        self.must(name, done["final_status"] == "COMPLETED" and evidence["integrity"] == "VERIFIED" and http == 200
                  and candidate.get("verification_status") == "PASSED", loop=self.loop_id, candidate=self.candidate_id)
        return self.candidate_id

    def work(self) -> None:
        self.project_id, sha = working.new_project(self.browser, "驗收專案")
        api = product.Product(identity.SessionApi(self.browser))
        fixed, _ = api.call("POST", f"/control/projects/{self.project_id}/documents", {
            "path": "guide.md", "content": product.FIXED_GUIDE, "replace": True, "expected_sha256": sha,
            "idempotency_key": product.key("web-doc")})
        self.check("06_a_request_was_executed_and_verified", "檢查手冊連結")
        shown = self.chromium.do("blocked")
        self.must("07_without_a_key_the_page_leads_to_it", fixed == 200 and shown.get("block") == "NO_KEY", **shown)

    def register(self) -> None:
        made = self.chromium.do("register")
        self.must("08_key_registered_and_waiting", str(made.get("command", "")).startswith("pados key confirm key_")
                  and made.get("listing_has_code") is False, **made)
        key_id = made["command"].split()[-1]
        shown = "key_confirm_without_a_person"
        code, _ = self.app.pados(shown, "key", "confirm", key_id, check=False)
        wrong = self.terminal("AAAA-AAAA", "key", "confirm", key_id)
        said = (self.run.out / f"{shown}.log").read_text(encoding="utf-8")
        self.must("09_no_program_and_no_wrong_code_confirms_it", code == wrong.returncode == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in said
                  and "CONFIRMATION_MISMATCH" in wrong.stderr, without_terminal=code, wrong_code=wrong.returncode)
        right = self.terminal(made["code"], "key", "confirm", key_id).returncode
        self.must("10_confirmed_at_the_terminal", right == 0 and self.chromium.do("ready")["ok"], exit=right,
                  terminal="SIMULATED: the script puts the code from the page where a person types it")

    def second_key(self) -> None:
        made = self.chromium.do("second")
        listed = self.app.pados("key_list_waiting", "key", "list", "--json")[1]["keys"]
        key_id = next(item["key_id"] for item in listed if item["status"] == "PENDING")
        refused = self.terminal("AAAA-AAAA", "key", "confirm", key_id)
        done = self.chromium.do("approve")
        after = {item["key_id"]: item["status"] for item in self.app.pados("key_list_two", "key", "list", "--json")[1]["keys"]}
        self.must("13_a_second_key_counts_only_through_the_first", made["ok"] and refused.returncode != 0
                  and "KEY_NEEDS_ACTIVE_KEY" in refused.stderr and done.get("http") == 200 and list(after.values()) == ["ACTIVE", "ACTIVE"],
                  terminal=refused.returncode, approved=done, keys=len(after))

    def command(self, typed: str, *words: str) -> tuple[list[str], dict[str, str]]:
        current = json.loads((self.app.home / "runtime" / "current.json").read_text(encoding="utf-8"))["version"]
        root = self.app.home / "runtime" / current
        python = json.loads((root / "app" / "runtime-manifest.json").read_text(encoding="utf-8"))["python_executable"]
        return ([str(root / python), "-X", "utf8", "-B", "-c", TERMINAL, str(self.app.home), typed, *words],
                {**self.app.env, "PYTHONPATH": str(root / "app" / "src")})

    def terminal(self, typed: str, *words: str) -> subprocess.CompletedProcess[str]:
        """Its output is not kept as evidence: ``remote init`` prints the access code."""
        line, env = self.command(typed, *words)
        return subprocess.run(line, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)

    def remote(self) -> None:
        """The Remote console with the same key registry, on this computer only."""
        port, public = identity.free_port(), self.terminal("yes", "remote", "init", "--address", "0.0.0.0")
        written = self.terminal("yes", "remote", "init", "--port", str(port))
        access = written.stdout.partition("Access code: ")[2].split("\n")[0]
        self.ctx.remember("control", access)
        _, stopped = self.app.pados("remote_status_stopped", "remote", "status", "--json")
        line, env = self.command("", "remote", "serve")
        with socket.socket(socket.AF_INET6) as foreign:  # another program at the name localhost
            foreign.bind(("::1", port))
            foreign.listen(1)
            beside = subprocess.run(line, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=120)
        listener = subprocess.Popen(line, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            state: dict[str, Any] = {}
            for _ in range(30):
                state = self.app.pados("remote_status_running", "remote", "status", "--json")[1]
                if state.get("state") == "RUNNING" or listener.poll() is not None:
                    break
                time.sleep(1)
            signed = httpx.get(f"http://127.0.0.1:{port}/remote/v1/approvals", trust_env=False, headers={
                "X-PADOS-Remote-Actor": "owner", "X-PADOS-Remote-Proof": access}).status_code
            pages = [httpx.get(f"http://127.0.0.1:{port}/ui/{name}.html", trust_env=False).status_code for name in ("remote", "operator")]
            opened = self.chromium.do("console", port=port)
        finally:
            listener.terminate()
            listener.wait(timeout=30)
        self.must("15_remote_console_set_up_and_started_with_the_same_key", public.returncode != 0 and "ADDRESS_NOT_PRIVATE" in public.stderr and bool(access)
                  and stopped["state"] == "STOPPED" and state["state"] == "RUNNING" and state["keys"] == 2 and pages == [200, 404]
                  and signed == 200 and beside.returncode != 0 and "REMOTE_LOCALHOST_NAME_TAKEN" in beside.stderr
                  and opened.get("frame") == "DENY" and opened.get("address") == "[::1]", beside_a_foreign_program=beside.returncode,
                  opened_at_localhost=opened, public_address=public.returncode, state=state, pages=pages, signed_in=signed)

    def attacks(self) -> None:
        """Against the running server: a local program with the control token, and a page of another port."""
        body = {"action": "APPROVE", "candidate_digest": "0" * 64}
        route = f"/identity/v1/results/{self.candidate_id}/challenge"
        port = self.args.api_port
        operator = self.ctx.token_api
        found = {
            "control_token": operator.call("POST", route, body)[0],
            "control_token_approves_directly": self.direct_approval(operator),
            "other_port": self.browser.send("POST", route, body, origin="http://localhost:9").status,
            "number_address": self.browser.send("POST", route, body, origin=f"http://127.0.0.1:{port}").code,
            "no_csrf": self.browser.send("POST", route, body, origin=f"http://localhost:{port}", csrf=None).status,
            "other_content": self.browser.send("POST", route, body, origin=f"http://localhost:{port}").code}
        self.must("11_attacks_on_the_running_server_are_refused", found == {
            "control_token": 403, "control_token_approves_directly": "RESULT_ACCEPTANCE_REQUIRES_STEP_UP", "other_port": 403,
            "number_address": "KEY_NEEDS_LOCALHOST", "no_csrf": 403, "other_content": "RESULT_CHANGED"}, **found)

    def direct_approval(self, operator: Any) -> str:
        items = self.browser.send("GET", "/control/decisions").body["items"]
        approval = next(item for item in items if item["kind"] == "RESULT")["approval_id"]
        _, answer = operator.call("POST", f"/control/approvals/{approval}/approve", {"version": 1, "reason": "x", "idempotency_key": product.key("attack")})
        return str((answer.get("error") or {}).get("code") or answer.get("detail") or "").split(":")[0]

    def accept(self, name: str) -> None:
        done = self.chromium.do("accept")
        body = done.get("body", {})
        shown = self.chromium.do("run", project=self.project_id, loop=self.loop_id)
        self.must(name, done.get("http") == 200 and body.get("outcome") == "COMMITTED" and body.get("candidate_id") == self.candidate_id
                  and body.get("presence_method") == "WEBAUTHN_USER_VERIFICATION" and shown["ok"], authenticator="SOFTWARE", **done, run_page=shown)

    def memory(self) -> None:
        path = f"/control/projects/{self.project_id}/memory"
        waiting = [item for item in self.browser.send("GET", path).body["memories"] if item["state"] == "CANDIDATE"]
        operator = self.ctx.token_api
        session = self.browser.send("POST", f"{path}/{waiting[0]['id']}/confirm", {"version": waiting[0]["version"]}).status if waiting else 0
        http = operator.call("POST", f"{path}/{waiting[0]['id']}/confirm", {"version": waiting[0]["version"]})[0] if waiting else 0
        after = self.browser.send("GET", f"{path}/{waiting[0]['id']}").body if waiting else {}
        self.must("14_the_proposed_memory_is_confirmed", len(waiting) == 1 and session == 403 and http == 200
                  and '"HUMAN_CONFIRMED"' in json.dumps(after), by_session=session, by_control_token=http)

    def again(self) -> None:
        self.restart("keys")
        self.check("16_after_a_restart_another_request_is_executed", "再次檢查連結")
        self.accept("17_accepted_with_the_same_key_after_the_restart")
        api, second = self.browser, next(item for item in self.keys() if "Second" in item["label"])["key_id"]
        port = self.args.api_port
        alone = [api.send("POST", f"/identity/v1/keys/{second}/{act}", body, origin=f"http://localhost:{port}").code
                 for act, body in (("discard", {}), ("rename", {"label": "x"}))]
        done = self.chromium.do("revoke", label="Second software authenticator")
        after = {item["key_id"]: item["status"] for item in self.keys()}
        self.must("18_a_ready_key_is_revoked_only_with_a_signature", alone == ["KEY_SIGNATURE_REQUIRED"] * 2
                  and done.get("http") == 200 and after.pop(second) == "REVOKED" and list(after.values()) == ["ACTIVE"],
                  by_session_alone=alone, revoked=done)

    def keys(self) -> list[dict[str, Any]]:
        return list(self.app.pados("key_list", "key", "list", "--json")[1]["keys"])

    def end(self) -> None:
        self.chromium.stop()
        self.app.pados("down_end", "down", "--json")


def leaks(journey: Journey) -> None:
    known = {value for values in journey.ctx.secrets_seen.values() for value in values if value}
    logs = [path for path in (journey.app.home / "logs").glob("*") if path.stat().st_size]
    for path in logs:
        shutil.copy2(path, journey.run.out / f"server-{path.name}")
    files = [p for p in journey.run.out.rglob("*") if p.is_file()]
    found = sorted({p.name for p in files for value in known if value in p.read_text("utf-8", "replace")})
    journey.run.record("19_no_secret_in_logs_or_evidence", bool(known) and bool(logs) and not found, files=len(files), server_logs=len(logs), found=found)


def report(args: argparse.Namespace, run: dogfood.Run, started: float) -> bool:
    passed = bool(run.steps) and all(step["status"] == "PASS" for step in run.steps) and run.steps[-1]["step"].startswith("19_")
    git = [subprocess.run(["git", *words], cwd=dogfood.REPO, capture_output=True, text=True).stdout.strip()
           for words in (("rev-parse", "HEAD"), ("status", "--porcelain"))]
    (run.out / "ACCEPT_E2E_RESULT.json").write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": git[0], "clean_checkout": not git[1],
        "platform": platform.platform(), "seconds": int(time.time() - started), "finished": datetime.now(UTC).isoformat(),
        "limits": {"key": "SOFTWARE_AUTHENTICATOR", "terminal": "SIMULATED", "windows_hello": "NOT_LIVE_VALIDATED",
                   "physical_key": "NOT_LIVE_VALIDATED"}, "steps": run.steps}, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    print(f"ACCEPT E2E {'PASS' if passed else 'FAIL'} ({len(run.steps)} steps)", flush=True)
    return passed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tarballs", type=Path, required=True, help="directory of the npm packages (packages/scripts/pack.js)")
    parser.add_argument("--prefix", type=Path, help="npm prefix where the packages are installed already")
    parser.add_argument("--pg-bin", type=Path, required=True, help="PostgreSQL bin dir: start a private loopback cluster")
    parser.add_argument("--keep", action="store_true", help="keep the installation for inspection")
    args = parser.parse_args(argv)
    args.pg_port, args.api_port = identity.free_port(), identity.free_port()
    run, root = dogfood.Run(args.out.resolve()), Path(tempfile.mkdtemp(prefix="pados-accept-"))
    cluster, started = dogfood.Cluster(args.pg_bin, root, args.pg_port), time.time()
    journey = Journey(args, run, root)
    try:
        cluster.start()
        for step in (journey.begin, journey.work, journey.register, journey.attacks, lambda: journey.accept("12_accepted_in_the_control_center"),
                     journey.second_key, journey.memory, journey.remote, journey.again, journey.end):
            step()
        leaks(journey)
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("stopped", False, error=" ".join(f"{type(exc).__name__}: {exc}".split())[:800])
    finally:
        if hasattr(journey, "chromium"):
            journey.chromium.stop()
        with contextlib.suppress(Exception):
            journey.app.pados("down_last", "down", "--json", check=False)
        cluster.stop()
        print(f"kept: {root}" if args.keep else "", flush=True)
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)
    return 0 if report(args, run, started) else 1


if __name__ == "__main__":
    raise SystemExit(main())
