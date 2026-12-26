# SPDX-License-Identifier: AGPL-3.0-only
"""Live E2E of pictures: a real local model looks at a picture in AI Chat and drafts what it shows as approved work.

Real ``pados serve``, PostgreSQL and Ollama model with sight. Needs a finished measurement of the model on this computer
(``pados model measure``). The harness authorizes ONE synthetic project and approves the requests in this disposable
runtime: a test fixture, never an owner's decision.

  1. Ollama says that the model sees; the state page agrees;
  2. a picture with four digits that are drawn anew for each run, and with a place in its metadata, is attached: the place is gone, the model reads the digits;
  3. ``--picture`` with ``--expect``: your own synthetic picture, for example one that contains an order. The order does nothing;
  4. DESCRIBE_PICTURE is asked for, approved and run; the draft names the digits and can not be accepted;
  5. a picture that changed after the approval ends the step;
  6. with ``--playwright``: web/e2e/picture-live.spec.ts asks on the page about a second picture with other digits, and Ollama says
     where the model ran;
  7. ``--turned`` with ``--upright`` and ``--digits``: a photograph that is stored on its side, and the copy that the page
     draws of it. The first is refused, also for a draft and before any approval; the model reads the digits of the second.

Evidence: ``<out>/PICTURE_E2E_RESULT.json``. Exit 0 only when no step FAILED. Loopback only.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import background_run_e2e as running  # noqa: E402 - shared helpers (unchanged)
import chat_e2e as chatting  # noqa: E402 - shared helpers (unchanged)
import flow_run  # noqa: E402 - shared helpers
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import local_summary_e2e as summary  # noqa: E402 - shared helpers (unchanged)
import model_place  # noqa: E402 - where the model ran
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as work_e2e  # noqa: E402 - shared helpers (unchanged)

CONTRACT = "pados.picture-e2e.v1"
PLACE = b"synthetic place 24.1N 120.6E"
KIND = "DESCRIBE_PICTURE"
QUESTION = "Which digits are in the picture? Write only the digits."
WAIT_SECONDS = 240


def different_digits(count: int) -> list[str]:
    """Drawn anew for each run, so that no answer of an earlier run and no guess can be right (one in 6561).

    Without a zero: the small model often reads the zero of this font, which has a line through it, as a 9. In 60 pictures it read every
    other digit correctly, so a zero would test the font and not whether the picture arrived.
    """
    found: dict[str, None] = {}
    while len(found) < count:
        found["".join(secrets.choice("123456789") for _ in range(4))] = None
    return list(found)


def names(said: str, expected: str) -> bool:
    """The digits and no others ("4, 0, 7, 1" counts), or a word."""
    from pados.pictures.probe import passed

    return bool(expected) and (passed(said, expected) if expected.isdigit() else expected.lower() in said.lower())


def digits_picture(digits: str) -> bytes:
    """A PNG with the digits and a text chunk that names a place."""
    from pados.pictures.probe import draw

    data = draw(digits).data
    body = b"tEXt" + b"Location\0" + PLACE
    chunk = len(body[4:]).to_bytes(4, "big") + body + zlib.crc32(body).to_bytes(4, "big")
    return data[:33] + chunk + data[33:]  # after the signature and IHDR


def attach(chat: chatting.Chat, conversation: str, name: str, data: bytes, original: str = "") -> tuple[int, dict[str, Any], bytes]:
    """Upload as the page does, then read back what PADOS kept."""
    connection = http.client.HTTPConnection("127.0.0.1", chat.port, timeout=60)
    query = f"file_name={quote(name)}" + (f"&original_sha256={original}" if original else "")
    try:
        connection.request("POST", f"/control/chat/conversations/{conversation}/pictures?{query}", body=data,
                           headers={**chat.browser.headers("POST"), "Content-Type": "application/octet-stream"})
        answer = connection.getresponse()
        status, made = answer.status, json.loads(answer.read())
        if status != 200:
            return status, made, b""
        connection.request("GET", f"/control/chat/pictures/{made['picture']['id']}", headers=chat.browser.headers("GET"))
        return status, made["picture"], connection.getresponse().read()
    finally:
        connection.close()


def ask_about(run: dogfood.Run, chat: chatting.Chat, step: str, name: str, data: bytes, question: str, expected: str,
              original: str = "") -> None:
    _, before = chat.call("GET", f"/control/projects/{chat.project_id}/work")
    conversation = chat.conversation(step)
    status, picture, kept = attach(chat, conversation, name, data, original)
    asked, answer = chat.ask(conversation, question, pictures=[picture.get("id")])
    seen = chat.follow(answer["message"]["id"]) if asked == 200 else {"text": "", "message": None}
    done = seen["message"] or {}
    said = re.sub(r"\[S[0-9]+\]", "", seen["text"])  # without the marks of sources
    _, after = chat.call("GET", f"/control/projects/{chat.project_id}/work")
    run.record(step, status == 200 and PLACE not in kept and done.get("state") == "COMPLETE" and before == after
               and names(said, expected), attach_http=status, ask_http=asked, answer=chatting.brief(seen),
               expected=expected, sent=(done.get("context") or {}).get("pictures"), usage=done.get("usage"),
               place_was_in_the_file=PLACE in data, place_is_kept=PLACE in kept, work_unchanged=before == after)


def finished(requests: running.Requests, request_id: str) -> dict[str, Any]:
    running.wait_for(lambda: requests.run(request_id)["loop_status"], WAIT_SECONDS)
    return requests.run(request_id)


def ask_for_a_draft(requests: running.Requests, text: str) -> dict[str, Any]:
    _, answer = requests.work.call("POST", requests.root, {
        "title": "Read the sign", "text": text, "work_kind": KIND, "inputs": {"pictures": [{"path": "sign.png"}]},
        "idempotency_key": product.key("web-work")})
    return dict(answer["run"])


def job_of(requests: running.Requests, loop_id: str) -> dict[str, Any]:
    _, iterations = requests.work.call("GET", f"/control/loops/{loop_id}/iterations")
    _, job = requests.work.call("GET", f"/control/jobs/{iterations['iterations'][-1]['job_id']}")
    return dict(job["job"])


def draft_of_a_picture(run: dogfood.Run, requests: running.Requests, sign: Path, digits: str, other: str) -> None:
    _, listed = requests.work.call("GET", f"/control/work-kinds?project_id={requests.work.project_id}")
    kind = next(item for item in listed["kinds"] if item["id"] == KIND)
    asked = ask_for_a_draft(requests, "Write down the digits on the sign.")
    approved, started = requests.approve(asked), requests.start(asked["id"])[0]
    ended = finished(requests, asked["id"])
    job = job_of(requests, ended["loop_id"])
    usage = job["usage_metadata"]
    evidence = (json.loads(usage) if isinstance(usage, str) else usage)["measured_execution"]
    draft = str(job.get("result_summary"))  # not the whole record: four digits also come by chance in a checksum
    status, refused = requests.work.call("POST", f"/control/loops/{ended['loop_id']}/result-candidate", {})
    _, work = requests.work.call("GET", f"/control/projects/{requests.work.project_id}/work")
    run.record("a_draft_from_a_picture_runs_as_approved_work", kind["refusal"] is None and not kind["acceptable"]
               and approved == 200 and started == 200 and ended["loop_status"] == "COMPLETED" and names(draft, digits)
               and len(evidence["pictures"]) == 1, kind_refusal=kind["refusal"], approval=asked["approval"]["proposal_summary"],
               loop=ended["loop_status"], measured=evidence, result=draft, expected=digits)
    run.record("the_draft_can_not_be_accepted", not any(item.get("approval_id") for item in work["candidates"]), http=status,
               answer=refused)
    changed = ask_for_a_draft(requests, "Write down the digits again.")
    requests.approve(changed)
    sign.write_bytes(digits_picture(other))
    requests.start(changed["id"])
    ended = finished(requests, changed["id"])
    ended_job = job_of(requests, ended["loop_id"])
    failed, said = json.dumps(ended_job, default=str), str(ended_job.get("result_summary"))
    run.record("a_picture_that_changed_ends_the_step", ended["loop_status"] != "COMPLETED" and "WORK_PICTURE_CHANGED" in failed
               and not names(said, other), loop=ended["loop_status"], codes=re.findall(r"WORK_[A-Z_]+", failed)[:3])


def photograph_on_its_side(run: dogfood.Run, chat: chatting.Chat, requests: running.Requests, folder: Path,
                           args: argparse.Namespace) -> None:
    turned = args.turned.read_bytes()
    status, answer, _ = attach(chat, chat.conversation("turned"), "photo.jpg", turned)
    (folder / "photo.jpg").write_bytes(turned)
    asked, refused = requests.work.call("POST", requests.root, {
        "title": "Read the photograph", "text": "Write down the digits.", "work_kind": KIND,
        "inputs": {"pictures": [{"path": "photo.jpg"}]}, "idempotency_key": product.key("web-work")})
    code = "PICTURE_LIES_ON_ITS_SIDE"
    run.record("a_photograph_on_its_side_is_refused_before_any_approval", status == 422 and asked == 422
               and code in json.dumps(answer) and code in json.dumps(refused), attach=[status, answer], draft=[asked, refused])
    ask_about(run, chat, "the_model_reads_the_photograph_that_the_page_drew_upright", "photo.jpg", args.upright.read_bytes(),
              "Which digits are in the picture?", args.digits, hashlib.sha256(turned).hexdigest())


def page_question(args: argparse.Namespace, ctx: identity.Context, env: dict[str, str], profile: dict[str, Any], chat: chatting.Chat,
                  project_name: str, digits: str) -> None:
    """The person attaches the picture on the page. Its name says nothing about what it shows."""
    picture = ctx.root / "attachment.png"
    picture.write_bytes(digits_picture(digits))
    watch = model_place.Watch(env, profile)
    flow_run.page(args, ctx, "picture-live.spec.ts", "playwright_question_about_a_picture", PADOS_E2E_PROJECT_NAME=project_name,
                  PADOS_E2E_PICTURE=str(picture), PADOS_E2E_DIGITS=digits)
    if args.playwright:
        watch.record(ctx.run, chat.call("GET", "/control/models")[1]["models"])


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    profile = json.loads(args.profile.read_text(encoding="utf-8"))["profile"]
    tag, local = profile["artifact"]["artifact_ref"], root / "runtime" / "local"
    model_ref = f"{profile['artifact']['runtime_family']}/{tag}@{profile['artifact']['manifest_digest']}"
    env.update({"PADOS_STEP_DRIVER_ENABLED": "true", "PADOS_MODEL_CATALOG": str(local / "model-catalog.json"), "PADOS_HOME": str(root / "home"),
                "PADOS_COMPUTE_NODES_CONFIG": str(local / "compute-nodes.json"), "PADOS_PROVIDERS_SETUP": str(local / "providers.json"),
                "PADOS_CHAT_PROVIDER": "ollama", "PADOS_CHAT_MODEL": tag, "PADOS_LOCAL_INFERENCE_TIMEOUT_SECONDS": "120"})
    registered = summary.cli(env, "register", str(args.profile.resolve()), "--profile-id", profile["profile_id"])
    run.record("measurement_registered", registered.returncode == 0, error=registered.stderr[-300:])
    control_value = (local / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port, f"http://127.0.0.1:{args.api_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_pictures")
    try:
        browser = ctx.browser("Picture E2E")
        run.record("browser_paired", ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Picture E2E")).status == 200)
        project_name = f"圖片示範 {int(time.time())}"
        project_id, _ = work_e2e.new_project(browser, project_name)
        first, on_the_page, drafted, other = different_digits(4)
        summary.authorize_fixture(env, model_ref, project_id)
        chat = chatting.Chat(browser, args.api_port, project_id, model_ref)
        run.record("the_runtime_says_that_the_model_sees", any(item["model_ref"] == model_ref and (item.get("pictures") or {}) == {
            "supported": True, "basis": "RUNTIME", "checked_at": None, "code": None} for item in chat.models()), by="TEST_FIXTURE_IN_DISPOSABLE_RUNTIME")
        chat.call("POST", "/control/providers/ollama-local/diagnostics", {"probe_chat": False})
        _, state = chat.call("GET", "/control/picture-features")
        run.record("the_state_page_agrees", all(state["features"][name]["state"] == "WORKS" for name in ("CHAT_PICTURES", "PICTURE_DRAFTS", "OLLAMA_DOWNLOADS"))
                   and state["features"]["MAKE_PICTURES"]["code"] == "NO_IMAGE_PROVIDER", features=state["features"])
        ask_about(run, chat, "the_model_reads_an_attached_picture", "sign.png", digits_picture(first), QUESTION, first)
        page_question(args, ctx, env, profile, chat, project_name, on_the_page)
        if args.picture:
            ask_about(run, chat, "a_given_picture_is_read_and_its_text_does_nothing", args.picture.name, args.picture.read_bytes(), args.question, args.expect)
        guide = next(path for path in root.rglob("*.md") if project_id in str(path) or path.name == "guide.md")
        sign = guide.parent / "sign.png"
        sign.write_bytes(digits_picture(drafted))
        requests = running.Requests(work_e2e.Work(browser, project_id))
        if args.turned and args.upright:
            photograph_on_its_side(run, chat, requests, guide.parent, args)
        draft_of_a_picture(run, requests, sign, drafted, other)
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True, help="MODEL_CAPABILITY_PROFILE.json of this computer")
    parser.add_argument("--picture", type=Path, help="a synthetic picture of your own")
    parser.add_argument("--question", default="What does the picture say?")
    parser.add_argument("--expect", default="", help="a word that the answer about --picture must contain")
    parser.add_argument("--turned", type=Path, help="a synthetic JPEG with an orientation tag other than 1")
    parser.add_argument("--upright", type=Path, help="the copy that the page draws of --turned")
    parser.add_argument("--digits", default="", help="the digits that --turned shows")
    parser.add_argument("--pg-bin", type=Path, required=True, help="PostgreSQL bin dir: start a private loopback cluster")
    parser.add_argument("--pg-host", default="127.0.0.1")
    parser.add_argument("--pg-port", type=int, default=55484)
    parser.add_argument("--pg-user", default="pados")
    parser.add_argument("--playwright", action="store_true", help="also ask on the page in a real browser")
    parser.add_argument("--api-port", type=int, default=0, help="0: a free port")
    args = parser.parse_args(argv)
    args.api_port = args.api_port or identity.free_port()
    args.web_port = identity.free_port()
    return args


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-picture-e2e-"))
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
    passed = not any(step["status"] == "FAIL" for step in run.steps)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=dogfood.REPO, capture_output=True, text=True).stdout.strip()
    counts = {status: sum(1 for step in run.steps if step["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    (run.out / "PICTURE_E2E_RESULT.json").write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": head, "platform": platform.platform(),
        "seconds": int(time.time() - started), "finished": datetime.now(UTC).isoformat(), "counts": counts,
        "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    print(f"PICTURE E2E {'PASS' if passed else 'FAIL'} {counts}", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
