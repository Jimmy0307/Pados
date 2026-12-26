# SPDX-License-Identifier: AGPL-3.0-only
"""A second PADOS joins as a device, does approved work, is lost in the middle of it, comes back and goes on.

    python scripts/dogfood/device_e2e.py --out EMPTY_FOLDER --pg-bin POSTGRES/bin --playwright

Real: both programs (each with its own data folder and process), ``pados node init/serve/add``, TLS between them, PostgreSQL, the goal,
its plan and approval, the receipt of the device, the page. Not real: the second computer (it is a second process on this one, so
no network, firewall or sleep is tried), its model (a small server whose answer can be held back), and the person at the terminal
who authorizes the device (a fixture calls the same function without the typed confirmation).
"""
from __future__ import annotations

import argparse
import contextlib
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
import background_run_e2e as background  # noqa: E402 - shared helpers
import chat_e2e as chatting  # noqa: E402 - shared helpers
import flow_run  # noqa: E402 - shared helpers
import identity_e2e as identity  # noqa: E402 - shared helpers
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers
import product_flow_e2e as product  # noqa: E402 - shared helpers
import work_management_e2e as work_e2e  # noqa: E402 - shared helpers

from tests.integration.device_live_support import MODEL, ModelStandIn  # noqa: E402 - a model server that can be held back

NAME = "第二台電腦"


def wait_for(look: Callable[[], bool], seconds: float = 90) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if look():
            return True
        time.sleep(0.3)
    return False


class Second:
    """The other computer: the same program with a data folder and a process of its own."""

    def __init__(self, ctx: identity.Context, model_port: int) -> None:
        self.run, self.home, self.port = ctx.run, ctx.root / "second", identity.free_port()
        (self.home / "config").mkdir(parents=True)
        (self.home / "config" / "pados.env").write_text("PADOS_ENV=local\n", encoding="utf-8")
        kept = {key: value for key, value in ctx.env.items() if not key.startswith("PADOS_")}
        self.env = {**kept, "PADOS_HOME": str(self.home), "PADOS_CONFIG_FILE": str(self.home / "config" / "pados.env"), "PADOS_ENV": "local",
                    "OLLAMA_BASE_URL": f"http://127.0.0.1:{identity.free_port()}"}  # it has no Ollama, and does not look at the owner's
        self.code, self.process = self.home / "join-code.txt", None
        self.made = self.pados("node_init", "node", "init", "--name", NAME, "--port", str(self.port), "--openai-url",
                               f"http://127.0.0.1:{model_port}", "--model", MODEL, "--code-file", str(self.code))

    def pados(self, name: str, *words: str) -> subprocess.CompletedProcess[str]:
        return self.run.command(name, [sys.executable, "-m", "pados.cli.main", *words], self.env, check=False)

    def listens(self) -> bool:
        with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", self.port), timeout=1):
            return True
        return False

    def start(self) -> bool:
        with (self.run.out / "node_serve.log").open("a", encoding="utf-8") as log:
            self.process = subprocess.Popen([sys.executable, "-m", "pados.cli.main", "node", "serve"], cwd=dogfood.WORK, env=self.env,
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        return wait_for(self.listens)

    def kill(self) -> None:
        if self.process is not None and self.process.poll() is None:
            chatting.kill_tree(self.process)


class Devices:
    def __init__(self, work: work_e2e.Work) -> None:
        self.work = work

    def page(self) -> dict[str, Any]:
        return dict(self.work.call("GET", f"/control/devices?project_id={self.work.project_id}")[1])

    def device(self) -> dict[str, Any]:
        return next(iter(self.page()["devices"]), {})

    def newest(self) -> dict[str, Any]:
        return next(iter(self.page()["work"]), {})

    def check(self, node_id: str) -> dict[str, Any]:
        return dict(self.work.call("POST", f"/control/devices/{node_id}/check", {})[1].get("device") or {})

    def summary(self, objective: str) -> tuple[int, str]:
        """Goal, task, plan, approval and start, as on the page. Gives the answer of the start and the run."""
        work = self.work
        work.create(objective)
        work.post("tasks", {"title": f"摘要：{objective}", "work_kind": "SUMMARIZE", "idempotency_key": product.key("web-task")})
        work.post("confirm", {"expected_hash": work.page["goal"]["content_hash"]})
        work.submit()
        work.approve()
        status, _ = work.post(f"plans/{work.plan()['id']}/start")
        return status, str(work.plan()["loop_id"])


def authorize(env: dict[str, str], node_id: str, project_id: str) -> None:
    """``pados node authorize`` without the confirmation that a person types."""
    from pados.compute_node.enrolment import authorize_device, available_models, check_device

    settings = flow_run.own_settings(env)
    _, evidence = check_device(settings, node_id)
    authorize_device(settings, node_id, projects=(project_id,), models=available_models(evidence), evidence=evidence)


def joins(ctx: identity.Context, second: Second, devices: Devices, elsewhere: Devices, model: ModelStandIn) -> str:
    run, project_id = ctx.run, devices.work.project_id
    listening = second.start()
    added = run.command("node_add", [sys.executable, "-m", "pados.cli.main", "node", "add", "--code-file", str(second.code)], ctx.env, check=False)
    ctx.remember("code", second.code.read_text(encoding="utf-8").strip())
    found = devices.device()
    node_id = str(found.get("node_id"))
    run.record("a_device_joins_with_its_code_and_may_do_nothing_yet", second.made.returncode == 0 and listening and added.returncode == 0
               and found.get("name") == NAME and found["authorized"] is False and found["encrypted"] is True, device=found, added=added.returncode)
    gets_no_work_without_authorization(run, elsewhere, model)
    authorize(ctx.env, node_id, project_id)
    allowed = devices.device()
    run.record("a_person_authorizes_it_for_one_project", allowed["authorized"] is True and allowed["projects"] == [project_id],
               projects=allowed["projects"], by="TEST_FIXTURE_IN_DISPOSABLE_RUNTIME")
    seen = devices.check(node_id)
    run.record("the_home_computer_sees_its_models_and_state", seen.get("state") == "ONLINE" and len(seen["models"]) == 1
               and MODEL in seen["models"][0]["model_id"] and bool(seen["measured_resources"]), device=seen)
    return node_id


def gets_no_work_without_authorization(run: dogfood.Run, devices: Devices, model: ModelStandIn) -> None:
    """In a project of its own that is never authorized: the device is known, reachable and chosen first there, and gets nothing."""
    work = devices.work
    ruled, _ = work.call("POST", "/control/devices/rule", {"project_id": work.project_id, "mode": "DEVICE_FIRST"})
    created = work.create("沒有授權的專案")
    work.post("tasks", {"title": "摘要手冊", "work_kind": "SUMMARIZE", "idempotency_key": product.key("web-task")})
    work.post("confirm", {"expected_hash": work.page["goal"]["content_hash"]})
    reasons = [item["reason"] for item in work.page["preview"]["left_out"]]  # the same steps give a plan once the device is authorized
    refused = work.submit()
    sent = devices.page()["work"]
    run.record("a_device_that_nobody_authorized_gets_no_work", ruled == created == 200 and refused == (409, "LOCAL_MODEL_NOT_READY")
               and reasons == ["LOCAL_MODEL_NOT_READY"] and model.calls == 0 and not sent, rule_http=ruled, refused=refused, left_out=reasons,
               work=sent, model_calls=model.calls)


def works(run: dogfood.Run, devices: Devices, model: ModelStandIn, node_id: str) -> None:
    ruled, _ = devices.work.call("POST", "/control/devices/rule", {"project_id": devices.work.project_id, "mode": "DEVICE_FIRST"})
    status, loop_id = devices.summary("知道手冊寫了什麼")
    ended = background.wait_for(lambda: background.loop_status(devices.work, loop_id))
    sent = devices.newest()
    run.record("approved_work_is_sent_to_the_device", ruled == 200 and status == 200 and sent.get("node_id") == node_id and model.calls == 1,
               rule_http=ruled, start_http=status, work=sent, model_calls=model.calls)
    receipt = devices.device()["last_receipt"] or {}
    run.record("the_device_did_the_work_and_gave_a_receipt", ended == "COMPLETED" and bool(sent.get("receipt_hash"))
               and receipt.get("receipt_hash") == sent.get("receipt_hash"), run=ended, receipt=receipt)


def is_lost_and_comes_back(run: dogfood.Run, devices: Devices, model: ModelStandIn, second: Second) -> None:
    before = model.calls
    model.hold.clear()
    status, loop_id = devices.summary("再摘要一次")
    asked = wait_for(lambda: model.calls == before + 1)
    second.kill()
    noticed = wait_for(lambda: devices.newest().get("state") == "WAITING_DEVICE")
    while_lost = background.loop_status(devices.work, loop_id)
    run.record("a_lost_device_is_noticed", status == 200 and asked and noticed and while_lost == "RUNNING", work=devices.newest(), run=while_lost)
    model.hold.set()
    back = second.start()
    ended = background.wait_for(lambda: background.loop_status(devices.work, loop_id))
    states = [item["state"] for item in devices.page()["work"]]
    run.record("the_device_comes_back_and_works_again", back and ended == "COMPLETED" and "INTERRUPTED" in states and model.calls == before + 2,
               run=ended, states=states, model_calls=model.calls)


def exercise(args: argparse.Namespace, ctx: identity.Context) -> None:
    with ModelStandIn(answer="手冊說明安裝方法。").running() as model:
        second, server = Second(ctx, model.port), None
        try:
            server = dogfood.start_server(ctx.run, ctx.env, ctx.api_port, "serve_home")
            browser, name = flow_run.paired(ctx, "Device E2E"), f"裝置 {int(time.time())}"
            project_id, _ = work_e2e.new_project(browser, name)
            devices = Devices(work_e2e.Work(browser, project_id))
            elsewhere = Devices(work_e2e.Work(browser, work_e2e.new_project(browser, f"{name} B")[0]))
            node_id = joins(ctx, second, devices, elsewhere, model)
            works(ctx.run, devices, model, node_id)
            is_lost_and_comes_back(ctx.run, devices, model, second)
            flow_run.page(args, ctx, "devices-live.spec.ts", "the_page_shows_the_device_and_its_work", PADOS_E2E_NODE_ID=node_id,
                          PADOS_E2E_PROJECT_NAME=name, PADOS_E2E_DEVICE_NAME=NAME)
        finally:
            model.hold.set()
            second.kill()
            if server is not None:
                dogfood.stop_server(server)
    product.leak_scan(ctx)


def settings(root: Path) -> dict[str, str]:
    local = root / "runtime" / "local"
    return {"PADOS_STEP_DRIVER_ENABLED": "true", "PADOS_COMPUTE_NODES_CONFIG": str(local / "compute-nodes.json"),
            "PADOS_PROVIDERS_SETUP": str(local / "providers.json"), "PADOS_MODEL_CATALOG": str(local / "model-catalog.json")}


def main(argv: list[str] | None = None) -> int:
    return flow_run.main(flow_run.parser(str(__doc__).splitlines()[0]).parse_args(argv), "device", exercise, settings)


if __name__ == "__main__":
    raise SystemExit(main())
