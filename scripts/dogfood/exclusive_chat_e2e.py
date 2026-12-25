# SPDX-License-Identifier: AGPL-3.0-only
"""Live E2E of Exclusive Inference Mode with a SMALL model: measured, authorized, used in chat and governed calls, ended.

Real ``pados serve``, PostgreSQL, ``pados exclusive run`` and llama.cpp. It pauses no program and asks no other runtime to
release its models (``suspend`` is empty, ``unload_ollama`` is false):

  1. the running model appears as a connection, is not authorized, and chat refuses it;
  2. a measurement of any other model is refused while the session runs;
  3. it is measured and registered with the normal commands; the harness authorizes ONE synthetic project in this
     disposable runtime. That is a test fixture, never an owner's authorization;
  4. chat and a governed call answer with it;
  5. the session's process is killed: calls are refused, the page says NEEDS_RESTORE, ``restore`` cleans up;
  6. a second session needs no new measurement and is ended: the model is gone again.

Evidence: ``<out>/EXCLUSIVE_CHAT_E2E_RESULT.json``. Exit 0 only when no step FAILED. Loopback only.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chat_e2e as chat_run  # noqa: E402 - shared helpers (unchanged)
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import local_summary_e2e as summary  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)

CONTRACT = "pados.exclusive-chat-e2e.v1"
PROVIDER = "exclusive-session"
QUESTION = "What is the capital of France? Answer in one short sentence."
MAX_MODEL_BYTES = 2 * 1024**3  # this script is for a small model; a large one needs the owner's own decision


def pados(env: dict[str, str], *arguments: str, timeout: int = 1800) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "pados.cli.main", *arguments], cwd=dogfood.WORK, env=env, text=True,
                          capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)


class Exclusive:
    """``pados exclusive run`` as a person starts it, and what the page shows about it."""

    def __init__(self, ctx: identity.Context, browser: identity.Browser) -> None:
        self.ctx, self.browser = ctx, browser
        self.process: subprocess.Popen[str] | None = None

    def read(self, path: str = "") -> dict[str, Any]:
        return dict(self.browser.send("GET", f"/control/exclusive-inference{path}").body)

    def start(self, name: str) -> dict[str, Any]:
        """The command is taken from the page's own check, as a person would copy it."""
        check = self.read("/preflight")["check"]
        arguments = str(check["command"]).split()[1:]
        with open(self.ctx.run.out / f"{name}.log", "w", encoding="utf-8") as log:
            self.process = subprocess.Popen([sys.executable, "-m", "pados.cli.main", *arguments], cwd=dogfood.WORK,
                                            env=self.ctx.env, stdout=log, stderr=subprocess.STDOUT, text=True)
        deadline = time.monotonic() + 180
        while (state := self.read())["state"] != "RUNNING" and time.monotonic() < deadline and self.process.poll() is None:
            time.sleep(1)
        return {"state": state["state"], "check": check, "session": state["session"]}

    def kill(self) -> None:
        """End our own command without any chance to tidy up."""
        if self.process is not None and self.process.poll() is None:
            chat_run.kill_tree(self.process)


def ask(chat: chat_run.Chat, title: str) -> tuple[int, dict[str, Any]]:
    return chat.call("POST", f"/control/chat/conversations/{chat.conversation(title)}/messages", {
        "question": QUESTION, "idempotency_key": product.key("chat"), "provider_id": PROVIDER, "model_ref": chat.model_ref,
        "mode": "OFF", "documents": [], "fallback": False})


def governed_call(env: dict[str, str], project_id: str) -> tuple[str, dict[str, Any]]:
    """The provider that a governed task gets, built from the same settings, with the evidence that its job keeps."""
    from pados.config import Settings
    from pados.providers.execution_binding import ExecutionIntent
    from pados.providers.factory import build_chat_provider

    settings = Settings(_env_file=None, **{key: value for key, value in env.items() if key.startswith("PADOS_")})
    provider = build_chat_provider(settings, intent=ExecutionIntent.TEXT_CHAT, project_id=project_id)
    answer = asyncio.run(provider.chat(QUESTION))
    return answer, dict(getattr(provider, "last_evidence", None) or {})


def measure_and_register(run: dogfood.Run, env: dict[str, str], model: str) -> str:
    measured = pados(env, "model", "measure", PROVIDER, model, "--license", "Apache-2.0")
    run.record("the_running_model_is_measured", measured.returncode == 0, output=measured.stdout[-600:],
               error=measured.stderr[-600:])
    result = json.loads(measured.stdout[measured.stdout.index("{"):])
    registered = pados(env, "model", "register", result["report"], "--profile-id", result["profile_id"])
    run.record("the_measurement_is_registered", registered.returncode == 0, output=registered.stdout[-300:],
               error=registered.stderr[-300:])
    return str(result["measured"])


def first_session(run: dogfood.Run, env: dict[str, str], page: Exclusive, chat: chat_run.Chat, args: argparse.Namespace) -> None:
    started = page.start("exclusive_first")
    run.record("the_command_of_the_page_starts_it", started["state"] == "RUNNING" and started["check"]["memory"]["fits"],
               **started)
    _, listed = chat.call("GET", "/control/providers")
    entry = next((item for item in listed["providers"] if item["provider_id"] == PROVIDER), None)
    models = [item for item in chat.models() if item["provider_id"] == PROVIDER]
    run.record("it_is_a_connection_but_not_authorized", entry is not None and not any(item["usable"] for item in models),
               provider=entry, models=models)
    other = pados(env, "model", "measure", "ollama-local", args.other_model, "--license", "Apache-2.0")
    run.record("every_other_model_is_refused", other.returncode != 0 and "EXCLUSIVE_SESSION" in other.stdout + other.stderr,
               output=(other.stdout + other.stderr)[-300:])
    chat.model_ref = measure_and_register(run, env, args.model.name)
    refused, answer = ask(chat, "Too early")
    run.record("registered_is_not_authorized", refused == 409, http=refused, answer=answer)
    summary.authorize_fixture(env, chat.model_ref, chat.project_id)


def answers(run: dogfood.Run, env: dict[str, str], chat: chat_run.Chat, name: str) -> None:
    status, asked = ask(chat, name)
    seen = chat.follow(asked["message"]["id"]) if status == 200 else {"message": None}
    done = seen["message"] or {}
    run.record(f"chat_answers_{name}", done.get("state") == "COMPLETE" and done["model"]["provider_id"] == PROVIDER
               and done["usage"]["output_basis"] == "MEASURED", http=status, asked=None if status == 200 else asked,
               **chat_run.brief(seen))
    try:
        answer, evidence = governed_call(env, chat.project_id)
        run.record(f"governed_call_answers_{name}", bool(answer.strip())
                   and evidence.get("chosen_by") == "EXCLUSIVE_SESSION_RUNNING", answer=answer, evidence=evidence)
    except Exception as exc:  # noqa: BLE001 - recorded as the failure of this step
        run.record(f"governed_call_answers_{name}", False, error=f"{type(exc).__name__}: {exc}")


def gone(run: dogfood.Run, page: Exclusive, chat: chat_run.Chat, name: str, state: str) -> None:
    shown = page.read()
    status, answer = ask(chat, name)
    run.record(name, shown["state"] == state and status in {409, 503} and not chat.usable(), state=shown["state"], http=status,
               answer=answer, last_receipt=shown["last_receipt"])


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    local, home = root / "runtime" / "local", root / "home"
    env.update({"PADOS_MODEL_CATALOG": str(local / "model-catalog.json"), "PADOS_HOME": str(home),
                "PADOS_COMPUTE_NODES_CONFIG": str(local / "compute-nodes.json"),
                "PADOS_PROVIDERS_SETUP": str(local / "providers.json"), "PADOS_CHAT_PROVIDER": "ollama",
                "PADOS_CHAT_MODEL": args.other_model,
                "PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS": "3600"})  # a measurement takes minutes; idle expiry is not tested
    env["PADOS_CONFIG_FILE"] = os.environ["PADOS_CONFIG_FILE"] = str(home / "pados.env")  # an installation of its own
    os.environ["PADOS_HOME"] = str(home)  # the fixture and the governed call run in this process
    (home / "exclusive-inference").mkdir(parents=True)
    (home / "exclusive-inference" / "config.json").write_text(json.dumps({
        "schema": "pados.exclusive-inference.config.v1", "suspend": [], "unload_ollama": False, "min_available_ram_mib": 3000,
        "min_free_vram_mib": 0, "ram_margin_mib": 1024, "runtime": {
            "executable": str(args.llama_server), "model": str(args.model), "port": identity.free_port(),
            "context_tokens": 8192, "ready_timeout_seconds": 120}}), encoding="utf-8")
    control_value = (local / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port, f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_exclusive")
    browser = ctx.browser("Exclusive E2E")
    page = Exclusive(ctx, browser)
    try:
        run.record("browser_paired", ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Exclusive E2E")).status == 200)
        project_id = summary.new_project(product.Product(identity.SessionApi(browser)), f"獨占示範 {int(time.time())}")
        chat = chat_run.Chat(browser, args.api_port, project_id, "")
        first_session(run, env, page, chat, args)
        answers(run, env, chat, "first")
        page.kill()
        gone(run, page, chat, "a_crash_refuses_every_call", "NEEDS_RESTORE")
        restored = pados(env, "exclusive", "restore")
        run.record("restore_after_the_crash", restored.returncode == 0, output=restored.stdout[-400:], error=restored.stderr[-300:])
        gone(run, page, chat, "after_restore_the_model_is_gone", "IDLE")
        run.record("a_second_session_starts", page.start("exclusive_second")["state"] == "RUNNING")
        answers(run, env, chat, "second_without_new_measurement")
        ended = pados(env, "exclusive", "restore", "--force")
        run.record("the_session_is_ended", ended.returncode == 0, output=ended.stdout[-400:], error=ended.stderr[-300:])
        gone(run, page, chat, "after_the_end_the_model_is_gone", "IDLE")
    finally:
        page.kill()
        pados(env, "exclusive", "restore")
        dogfood.stop_server(server)
    own = {os.getpid(), *(item.pid for item in psutil.Process().parents())}  # this flow has the model among its own options
    left = [item.pid for item in psutil.process_iter(["exe", "cmdline"])
            if item.pid not in own and str(args.model) in (item.info["cmdline"] or [])]
    run.record("no_model_server_is_left", not left, processes=left)
    product.leak_scan(ctx)


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True, help="a small GGUF file (at most 2 GiB)")
    parser.add_argument("--llama-server", type=Path, required=True)
    parser.add_argument("--other-model", default="qwen3:8b", help="an Ollama model; it is only refused, never loaded")
    parser.add_argument("--pg-bin", type=Path, required=True, help="PostgreSQL bin dir: start a private loopback cluster")
    parser.add_argument("--pg-host", default="127.0.0.1")
    parser.add_argument("--pg-port", type=int, default=55484)
    parser.add_argument("--pg-user", default="pados")
    args = parser.parse_args(argv)
    if args.model.stat().st_size > MAX_MODEL_BYTES:
        parser.error("this script takes a small model only")
    args.api_port, args.web_port = identity.free_port(), identity.free_port()
    return args


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-exclusive-e2e-"))
    cluster = dogfood.Cluster(args.pg_bin, root, args.pg_port)
    started = time.time()
    try:
        cluster.start()
        exercise(args, run, root, identity.prepare(args, run, root, ""))
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("unexpected_failure", False, error=f"{type(exc).__name__}: {exc}"[:800])
    finally:
        cluster.stop()
        with contextlib.suppress(OSError):
            shutil.rmtree(root, ignore_errors=True)
    counts = {status: sum(1 for s in run.steps if s["status"] == status) for status in ("PASS", "FAIL")}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=dogfood.REPO, capture_output=True, text=True).stdout.strip()
    (run.out / "EXCLUSIVE_CHAT_E2E_RESULT.json").write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "FAIL" if counts["FAIL"] else "PASS", "commit": head,
        "platform": platform.platform(), "seconds": int(time.time() - started), "counts": counts, "steps": run.steps},
        indent=2, default=str), encoding="utf-8")
    print(f"EXCLUSIVE CHAT E2E {counts}", flush=True)
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
