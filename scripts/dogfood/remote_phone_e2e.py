# SPDX-License-Identifier: AGPL-3.0-only
"""Live E2E: a task from the phone to its accepted result (docs/remote/REMOTE_OPERATIONS_V1.md, "A task sent from the phone").

A real ``pados serve`` with its step driver and the Remote surface on loopback, a real PostgreSQL, and with
``--playwright`` two real browsers against them (web/e2e/remote-phone-live.spec.ts): a phone of 390 px that signs in to the
Remote console with the software authenticator of Chromium, and a paired Control Center. The phone sends a task, the person
gives it its kind of work and approves it, the run completes, and the phone accepts the result with a step-up. Then a second
run that stopped is cancelled from the phone, and the phone loses its connection and comes back.

Afterwards the same server refuses, over HTTP: a wrong proof, an actor without job control, an actor of another project, a
resume, and a decision without a step-up; a repeated intent is answered from the ledger. Nothing listens outside 127.0.0.1.

The physical security key is not tested here (NOT_LIVE_VALIDATED). Evidence: ``<out>/REMOTE_PHONE_E2E_RESULT.json``.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import identity_e2e as identity  # noqa: E402 - shared helpers, unchanged
import local_dogfood_e2e as dogfood  # noqa: E402
import product_flow_e2e as product  # noqa: E402
import work_management_e2e as work_e2e  # noqa: E402

sys.path.insert(0, str(work_e2e.REPO))
from tests.remote.presence_support import SoftwareAuthenticator  # noqa: E402

CONTRACT = "pados.remote-phone-e2e.v1"
SPEC = "e2e/remote-phone-live.spec.ts"
LANES = {"operational": "remote_phone_operational", "proof": "remote_phone_proof", "corpus": "remote_phone_corpus"}
# PKCS#8 of a P-256 key: a fixed header, the private value, a fixed header, the public point (RFC 5915, RFC 5958).
_PKCS8 = (bytes.fromhex("308187020100301306072a8648ce3d020106082a8648ce3d030107046d306b0201010420"), bytes.fromhex("a144034200"))


class Phones:
    """The operator's Remote configuration: who may do what, and the public key of the owner's authenticator."""

    def __init__(self, root: Path, web_port: int, projects: dict[str, str]) -> None:
        self.root, self.port, self.projects = root / "remote", web_port, projects
        self.device = SoftwareAuthenticator(origin=f"http://localhost:{web_port}")
        self.proofs = {actor: secrets.token_hex(32) for actor in ("owner", "viewer", "neighbour")}
        self.root.mkdir(parents=True, exist_ok=True)

    def _actor(self, actor: str, project: str, **rights: Any) -> dict[str, Any]:
        return {"actor_id": actor, "credential_hash": hashlib.sha256(self.proofs[actor].encode()).hexdigest(),
                "projects": [self.projects[project]], **rights}

    def write(self) -> Path:
        path = self.root / "remote.json"
        path.write_text(json.dumps({
            "bind_host": "127.0.0.1", "port": self.port, "staging_root": str(self.root / "staging"),
            "ledger_path": str(self.root / "ledger" / "intents.jsonl"),
            "actors": [self._actor("owner", "library", may_approve=True, may_control_jobs=True,
                                   presence_credentials=[self.device.descriptor("software-authenticator")]),
                       self._actor("viewer", "library"),
                       self._actor("neighbour", "garden", may_approve=True, may_control_jobs=True)],
            "presence": {"rp_id": "localhost", "origins": [self.device.origin]}}, indent=2), encoding="utf-8")
        return path

    def seed(self, target: Path) -> Path:
        """What the software authenticator of the browser needs. The file lives in the private temporary folder."""
        head, middle = _PKCS8
        point = b"\x04" + self.device.x.to_bytes(32, "big") + self.device.y.to_bytes(32, "big")
        key = head + self.device.private_key.to_bytes(32, "big") + middle + point
        target.write_text(json.dumps({"actor": "owner", "access": self.proofs["owner"],
                                      "pkcs8": base64.b64encode(key).decode(),
                                      "key_handle": base64.b64encode(self.device.credential_id).decode()}), encoding="utf-8")
        return target


class Remote:
    def __init__(self, port: int, phones: Phones) -> None:
        self.api, self.phones = dogfood.Api(port, ""), phones

    def call(self, actor: str, method: str, path: str, body: Any = None, proof: str | None = None) -> tuple[int, Any]:
        return self.api.call(method, f"/remote/v1{path}", body, control=None, headers={
            "X-PADOS-Remote-Actor": actor, "X-PADOS-Remote-Proof": proof or self.phones.proofs[actor]})


def browser_part(ctx: identity.Context, args: Any, phones: Phones, sha: str) -> None:
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_PHONE_SEED": str(phones.seed(ctx.root / "phone.json")), "PADOS_E2E_PYTHON": sys.executable,
                "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}", "PADOS_E2E_GUIDE_SHA": sha,
                "PADOS_E2E_PROJECT_ID": phones.projects["library"],
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"),
                "PADOS_E2E_EVIDENCE_DIR": str(evidence), "PYTHONUTF8": "1"})
    argv = ["npx", "playwright", "test", SPEC, "--reporter=list", "--workers=1", "--output", str(ctx.run.out / "playwright")]
    result = subprocess.run(argv, cwd=work_e2e.REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=900, shell=os.name == "nt")
    (ctx.run.out / "playwright_phone.log").write_text(f"exit={result.returncode}\n{result.stdout}\n{result.stderr}", encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    ctx.run.record("playwright_phone_to_accepted_result", result.returncode == 0 and any("1 passed" in line for line in summary)
                   and not any("skipped" in line for line in summary),
                   exit=result.returncode, summary=summary, screenshots=sorted(item.name for item in evidence.glob("*.png")))


def accepted_state(run: dogfood.Run, remote: Remote, args: Any) -> None:
    tasks = remote.call("owner", "GET", "/work-map")[1]["tasks"]
    done = next((task for task in tasks if task["stage"] == "RESULT_ACCEPTED"), {})
    with dogfood._connect(args.pg_host, args.pg_port, args.pg_user, os.environ.get("PADOS_DB_PASSWORD", ""), LANES["proof"]) as proof:
        commits = [str(row[0]) for row in proof.execute("SELECT status FROM state_proof_commits").fetchall()]
    run.record("the_accepted_result_is_in_the_project_state", commits == ["COMMITTED"] and len(done.get("receipts", [])) == 2
               and [job["status"] for job in done.get("assignments", [])] == ["SUCCEEDED"], commits=commits, task=done)
    answers = [remote.call("owner", "GET", path) for path in ("/work-map", "/attention", "/jobs")]
    text = json.dumps([body for _, body in answers])
    leaks = [part for part in (str(args.workspace), str(args.workspace).replace("\\", "\\\\"), "stdout", "command_id") if part in text]
    run.record("the_phone_receives_no_path_or_command", [status for status, _ in answers] == [200] * 3 and bool(answers[0][1]["tasks"])
               and bool(answers[2][1]["jobs"]) and not leaks, leaks=leaks, characters=len(text))


# Each for its own reason: who is not known, who may not do it, and a request that may not say this at all.
REFUSED = {"wrong_proof": 401, "viewer_may_not_cancel": 403, "neighbour_may_not_cancel": 403, "neighbour_own_project_in_the_body": 422,
           "client_chooses_no_kind": 422}


def refusals(run: dogfood.Run, remote: Remote, phones: Phones) -> None:
    jobs = remote.call("owner", "GET", "/jobs")[1]["jobs"]
    loop = next(row["run_id"] for row in jobs if row["run_id"].startswith("loop:"))
    body = {"project_id": phones.projects["library"]}
    path = f"/jobs/{loop.replace(':', '%3A')}"
    answers = {
        "wrong_proof": remote.call("owner", "GET", "/jobs", proof="x" * 64)[0],
        "viewer_may_not_cancel": remote.call("viewer", "POST", f"{path}/cancel", {**body, "intent_id": "e2e-viewer-1"})[0],
        "neighbour_may_not_cancel": remote.call("neighbour", "POST", f"{path}/cancel", {**body, "intent_id": "e2e-neighbour-1"})[0],
        "neighbour_own_project_in_the_body": remote.call("neighbour", "POST", f"{path}/cancel", {
            "project_id": phones.projects["garden"], "intent_id": "e2e-neighbour-2"})[0],
        "client_chooses_no_kind": remote.call("owner", "POST", "/intents", {**body, "intent_id": "e2e-kind-1", "intent_type": "START_TASK",
                                              "human_message": "x", "work_kind": "CHECK_LINKS"})[0],
    }
    run.record("refusals_hold", answers == REFUSED, **answers)
    seen = remote.call("neighbour", "GET", "/work-map")[1]
    run.record("another_project_sees_nothing", seen["tasks"] == [] and seen["runs"] == [] and phones.projects["library"] not in json.dumps(seen))
    resumed = remote.call("owner", "POST", f"{path}/resume", {**body, "intent_id": "e2e-resume-1"})
    ended = remote.call("owner", "POST", f"{path}/cancel", {**body, "intent_id": "e2e-cancel-1"})
    run.record("no_remote_resume_and_no_second_end", (resumed[1] or {}).get("outcome") == "JOB_ALREADY_TERMINAL"
               and (ended[1] or {}).get("outcome") == "JOB_ALREADY_TERMINAL", resume=resumed, cancel=ended)
    sent = {**body, "intent_id": "e2e-task-1", "intent_type": "START_TASK", "human_message": "Count the chapters"}
    first, second = (remote.call("owner", "POST", "/intents", sent) for _ in range(2))
    tasks = [task for task in remote.call("owner", "GET", "/work-map")[1]["tasks"] if task["original_intent"] == "Count the chapters"]
    run.record("a_repeated_intent_is_one_draft", first[0] == second[0] == 200 and len(tasks) == 1 and tasks[0]["stage"] == "DRAFT",
               first=first[0], second=second[0], tasks=len(tasks))


def start_listener(run: dogfood.Run, env: dict[str, str], port: int) -> Any:
    """``pados remote serve`` of the installation: its console, at the address that the phone opens. In a checkout Vite has that port."""
    with (run.out / "serve_listener.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-m", "pados.cli.main", "remote", "serve"], cwd=dogfood.WORK, env=env, stdout=log,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                   creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
    try:
        dogfood.wait_until_healthy(f"http://127.0.0.1:{port}/ui/remote.html", process, "serve_listener")
    except BaseException:
        dogfood.stop_server(process)
        raise
    return process


def exercise(args: Any, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port, f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server, listener = dogfood.start_server(run, env, args.api_port, "serve_setup"), None
    try:
        browser = ctx.browser("Remote E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Remote E2E"))
        library, sha = work_e2e.new_project(browser, "圖書館手冊")
        garden, _ = work_e2e.new_project(browser, "花園手冊")
        fixed = work_e2e.Work(browser, library).call("POST", f"/control/projects/{library}/documents", {
            "path": "guide.md", "content": product.FIXED_GUIDE, "replace": True, "expected_sha256": sha, "idempotency_key": product.key("web-doc")})
        run.record("two_projects_ready", paired.status == 200 and fixed[0] == 200, http=fixed[0])
        phones = Phones(root, args.web_port, {"library": library, "garden": garden})
        env["PADOS_REMOTE_CONFIG"] = str(phones.write())
        dogfood.stop_server(server)
        server = dogfood.start_server(run, env, args.api_port, "serve_remote")
        if dogfood.INSTALLED:
            listener = start_listener(run, env, args.web_port)
        remote = Remote(args.web_port if listener else args.api_port, phones)
        if args.playwright:
            browser_part(ctx, args, phones, fixed[1]["document"]["sha256"])
            accepted_state(run, remote, args)
            refusals(run, remote, phones)
        else:
            identity.note(run, "playwright_phone", "SKIPPED", reason="run without --playwright")
        for value in phones.proofs.values():
            ctx.remember("control", value)
    finally:
        if listener is not None:
            dogfood.stop_server(listener)
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def write_result(args: Any, run: dogfood.Run, started: float) -> bool:
    counts = {status: sum(1 for step in run.steps if step["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work_e2e.REPO, capture_output=True, text=True).stdout.strip()
    target = run.out / "REMOTE_PHONE_E2E_RESULT.json"
    target.write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "FAIL" if counts["FAIL"] else "PASS", "commit": head, "counts": counts,
        "authenticator": "Chromium virtual authenticator (software); physical security key NOT_LIVE_VALIDATED",
        "seconds": int(time.time() - started), "finished": datetime.now(UTC).isoformat(),
        "options": {"playwright": args.playwright}, "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    print(f"REMOTE PHONE E2E {'FAIL' if counts['FAIL'] else 'PASS'} {counts} -> {target}", flush=True)
    return not counts["FAIL"]


def main(argv: list[str] | None = None) -> int:
    args = work_e2e.parse(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-remote-e2e-"))
    args.workspace = root
    dogfood.LANES.update(LANES)  # own databases: never those of another runner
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
