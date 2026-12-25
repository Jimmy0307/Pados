# SPDX-License-Identifier: AGPL-3.0-only
"""One question that no local model may answer goes to a cloud model after a person approved exactly it: offer, cost, limit, audit.

    python scripts/dogfood/cloud_e2e.py --out EMPTY_FOLDER --pg-bin POSTGRES/bin --profile MODEL_CAPABILITY_PROFILE.json --playwright

Real: ``pados serve``, PostgreSQL, the local model of ``--profile`` in the first project, the pages, the audit log and the ledger of costs.
Not real: the cloud model and its gateway (tests/compute_node/gateway_sim.py, a process on this computer; no text leaves it), and
the person at the terminal who authorizes the models (a fixture calls the same functions without the typed confirmation).
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
import chat_e2e as chatting  # noqa: E402 - shared helpers
import flow_run  # noqa: E402 - shared helpers
import gateway_simulated_e2e as gateways  # noqa: E402 - the simulated gateway
import identity_e2e as identity  # noqa: E402 - shared helpers
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers
import local_summary_e2e as summary  # noqa: E402 - shared helpers
import product_flow_e2e as product  # noqa: E402 - shared helpers

MODEL, PROVIDER = "sim-small", "sim-gateway"
QUESTION = "Why does the quokka pump stop after 417 hours?"


class Cloud:
    def __init__(self, ctx: identity.Context, chat: chatting.Chat, sim: gateways.Sim) -> None:
        self.ctx, self.chat, self.sim = ctx, chat, sim

    def sent(self) -> int:
        time.sleep(2)  # an answer is made in the background: a call that should not happen must have had the time to happen
        return int(self.sim.stats()["generate_requests"])

    def offer(self, conversation: str, question: str = QUESTION) -> tuple[int, Any]:
        return self.chat.call("POST", f"/control/chat/conversations/{conversation}/cloud-offer", {"question": question})

    def approve(self, conversation: str, offer_id: str, question: str = QUESTION) -> tuple[int, Any]:
        return self.chat.call("POST", f"/control/chat/conversations/{conversation}/cloud-approval", {
            "question": question, "offer_id": offer_id, "idempotency_key": product.key("cloud")})

    def audited(self) -> list[dict[str, Any]]:
        from sqlalchemy import text

        from pados.db.engine import session_scope

        with session_scope(flow_run.own_settings(self.ctx.env)) as session:
            return [dict(item) for item in session.execute(text(
                "SELECT after_state FROM audit_events WHERE event_type = 'CLOUD_ESCALATION_APPROVED' ORDER BY created_at")).scalars()]


def authorize_gateway(env: dict[str, str], project_id: str) -> None:
    """``pados model authorize-gateway`` without the confirmation that a person types."""
    from pados.cli.model import grant
    from pados.compute_node.gateway_contract import load_gateway_contract
    from pados.enterprise.classification import DataClassification
    from pados.runtime_plane.plan import gateway_model_ref

    contract = load_gateway_contract(Path(env["PADOS_E2E_CONTRACT"]))
    grant(flow_run.own_settings(env), gateway_model_ref(PROVIDER, MODEL, contract), (project_id,), endpoint=f"http://127.0.0.1:{env['PADOS_API_PORT']}",
          node_name="gateway-model", ceiling=DataClassification.INTERNAL)


def one_question(cloud: Cloud) -> str:
    run, chat = cloud.ctx.run, cloud.chat
    conversation = chat.conversation("Cloud")
    status, view = cloud.offer(conversation)
    offers = view.get("offers", [])
    changed, _ = cloud.approve(conversation, offers[0]["offer_id"], "Another question?") if offers else (0, None)
    records, sent = cloud.audited(), cloud.sent()  # the last look before the approval: nothing may stand between them
    run.record("nothing_leaves_before_the_approval", status == 200 and view["reasons"] == ["NO_LOCAL_MODEL"] and len(offers) == 1
               and changed == 409 and sent == 0 and records == [], view=view, other_question_http=changed, sent=sent)
    status, answer = cloud.approve(conversation, offers[0]["offer_id"])
    done = chat.follow(answer["message"]["id"])["message"]
    again, _ = chat.call("POST", f"/control/chat/messages/{done['id']}/retry", {"idempotency_key": product.key("cloud"), "model": None})
    run.record("one_approval_sends_one_question", status == 200 and done["state"] == "COMPLETE" and done["content"].startswith("SIMULATED")
               and done["label"] == "UNVERIFIED_MODEL_OUTPUT" and again == 409 and cloud.sent() == 1, http=status, answer=done["content"],
               again_http=again, sent=cloud.sent())
    usage = done["usage"]
    wanted = (usage["input_tokens"] * 100 + usage["output_tokens"] * 200) / 1_000_000
    _, totals = chat.call("GET", f"/control/model-usage?project_id={chat.project_id}")
    run.record("the_cost_is_counted_from_the_entered_price", usage["currency"] == "USD" and abs(float(usage["cost"]) - wanted) < 1e-6
               and offers[0]["cost"]["currency"] == "USD" and totals["by_model"][0]["calls"] == 1, usage=usage, offered=offers[0]["cost"])
    records = cloud.audited()
    run.record("the_audit_names_the_approval_and_not_the_text", len(records) == 1 and records[0]["offer_id"] == offers[0]["offer_id"]
               and records[0]["provider_id"] == PROVIDER and "quokka" not in json.dumps(records), records=records)
    return str(offers[0]["model_ref"])


def chosen_by_hand(cloud: Cloud, model_ref: str) -> None:
    """The other way that the guide names: a person picks the authorized cloud model in the list. PADOS names it as one and never picks it."""
    chat = chatting.Chat(cloud.chat.browser, cloud.ctx.api_port, cloud.chat.project_id, model_ref)
    listed = [item for item in chat.models() if item["usable"]]
    approvals, before = cloud.audited(), cloud.sent()
    status, answer = chat.call("POST", f"/control/chat/conversations/{chat.conversation('By hand')}/messages", {
        "question": QUESTION, "idempotency_key": product.key("chat"), "provider_id": PROVIDER, "model_ref": model_ref, "mode": "OFF",
        "documents": [], "fallback": False})
    done = chat.follow(answer["message"]["id"])["message"] if status == 200 else {}
    sent, out = cloud.sent(), cloud.sim.stats()["received"][-1]
    model = done.get("model") or {}
    cloud.ctx.run.record(
        "a_cloud_model_chosen_by_hand_gets_the_question_and_nothing_else",
        [(item["model_ref"], item["measured"]) for item in listed] == [(model_ref, False)] and done.get("state") == "COMPLETE" and sent == before + 1
        and model.get("model_ref") == model_ref and "escalation" not in model and cloud.audited() == approvals
        and QUESTION in out["text"] and out["model"] == MODEL and "SIMULATED" not in out["text"],
        choice="the person's own, in the list of models; no offer and no approval record", http=status, went_out=out, answered_by=model, listed=listed)


def limited(cloud: Cloud) -> None:
    before = cloud.sent()
    body = {"provider_id": PROVIDER, "currency": "USD", "amount": "0"}
    by_session, _ = cloud.chat.call("PUT", "/control/spending-limits", body)
    by_token, _ = cloud.ctx.token_api.call("PUT", "/control/spending-limits", body)
    conversation = cloud.chat.conversation("Over the limit")
    _, view = cloud.offer(conversation)
    refusal = view["offers"][0]["cost"]["refusal"]
    status, answer = cloud.approve(conversation, view["offers"][0]["offer_id"])
    cloud.ctx.run.record("the_limit_refuses_the_next_call", by_session == 403 and by_token == 200 and refusal is not None and status == 409
                         and cloud.sent() == before, session_http=by_session, token_http=by_token, refusal=refusal, http=status, answer=answer)


def exercise(args: argparse.Namespace, ctx: identity.Context) -> None:
    sim = gateways.Sim({**os.environ, gateways.KEY_ENV: ctx.env[gateways.KEY_ENV], "PYTHONUTF8": "1"}, ctx.run.out / "sim.log")
    sim.start()
    server = None
    try:
        gateways.write_runtime(ctx.root / "gateway", gateways.sim_contract(f"http://127.0.0.1:{sim.port}"), None)
        profile = json.loads(args.profile.read_text(encoding="utf-8"))["profile"]
        artifact = profile["artifact"]
        local_ref = f"{artifact['runtime_family']}/{artifact['artifact_ref']}@{artifact['manifest_digest']}"
        registered = summary.cli(ctx.env, "register", str(args.profile.resolve()), "--profile-id", profile["profile_id"])
        ctx.run.record("measurement_registered", registered.returncode == 0, error=registered.stderr[-300:])
        server = dogfood.start_server(ctx.run, ctx.env, ctx.api_port, "serve_cloud")
        browser = flow_run.paired(ctx, "Cloud E2E")
        api, stamp = product.Product(identity.SessionApi(browser)), int(time.time())
        local, remote = summary.new_project(api, f"本機 {stamp}"), summary.new_project(api, f"雲端 {stamp}")
        summary.authorize_fixture(ctx.env, local_ref, local)
        for project_id in (local, remote):
            authorize_gateway(ctx.env, project_id)
        price = {"provider_id": PROVIDER, "model_name": MODEL, "currency": "USD", "input_per_million": "100", "output_per_million": "200"}
        ctx.token_api.call("PUT", "/control/model-prices", price)
        cloud = Cloud(ctx, chatting.Chat(browser, ctx.api_port, remote, ""), sim)
        ctx.remember("control", ctx.env[gateways.KEY_ENV])  # no log and no evidence may hold it either
        first = Cloud(ctx, chatting.Chat(browser, ctx.api_port, local, local_ref), sim)
        _, view = first.offer(first.chat.conversation("Local"))
        ctx.run.record("no_offer_while_a_local_model_can_answer", view["offers"] == [] and view["refusal"] == "LOCAL_MODEL_CAN_ANSWER"
                       and sim.stats()["generate_requests"] == 0, view=view)
        model_ref = one_question(cloud)
        flow_run.page(args, ctx, "cloud-live.spec.ts", "the_page_shows_the_offer_and_the_person_approves", PADOS_E2E_PROJECT_NAME=f"雲端 {stamp}")
        chosen_by_hand(cloud, model_ref)
        limited(cloud)
    finally:
        if server is not None:
            dogfood.stop_server(server)
        sim.stop()
    product.leak_scan(ctx)


def settings(root: Path) -> dict[str, str]:
    folder = root / "gateway"
    local = root / "runtime" / "local"
    return {"PADOS_PROVIDERS_SETUP": str(folder / "local" / "providers.json"), "PADOS_E2E_CONTRACT": str(folder / "private" / "gateway-contract.json"),
            "PADOS_MODEL_CATALOG": str(local / "model-catalog.json"), "PADOS_COMPUTE_NODES_CONFIG": str(local / "compute-nodes.json"),
            gateways.KEY_ENV: "sim-" + secrets.token_hex(12)}


def main(argv: list[str] | None = None) -> int:
    parser = flow_run.parser(str(__doc__).splitlines()[0])
    parser.add_argument("--profile", type=Path, required=True, help="MODEL_CAPABILITY_PROFILE.json of a model on this computer")
    return flow_run.main(parser.parse_args(argv), "cloud", exercise, settings)


if __name__ == "__main__":
    raise SystemExit(main())
