# SPDX-License-Identifier: AGPL-3.0-only
"""``pados node``: let this computer work for another one, and use other computers from here.

On the computer that helps: ``init`` (once) and ``serve``. On the home computer: ``add`` with the join code, then
``authorize``. The two are separate on purpose: a registered device may do nothing. ``authorize`` is a person's decision
and needs a real terminal and a typed confirmation; ``revoke`` and ``remove`` only narrow and need neither.
"""
from __future__ import annotations

import json
import os
import socket
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import httpx
import typer
from pydantic import ValidationError

from pados.compute_node.config import NodeConfig, is_loopback_host, is_private_host, validate_bind
from pados.compute_node.device_registry import DeviceError, devices, load_registry, owner_directory, registry_path
from pados.compute_node.enrolment import (
    add_device,
    authorize_device,
    available_models,
    check_device,
    remove_device,
    revoke_device,
)
from pados.compute_node.node_setup import (
    CONFIG_NAME,
    MAX_CODE_CHARS,
    TEST_SERVER,
    ModelServer,
    NodePlan,
    decode_join_code,
    init_node,
    join_code,
    rotate_node,
)
from pados.compute_node.node_server import server_options
from pados.compute_node.registry import NodeRegistration
from pados.compute_node.targets import approval_notice
from pados.config import Settings, get_settings
from pados.enterprise.classification import DataClassification
from pados.identity import fs_security
from pados.identity.person import NotConfirmed, confirmed

node_app = typer.Typer(no_args_is_help=True, help="Other computers: make this one a device, or add and authorize one.")
DeviceArgument = Annotated[str, typer.Argument(help="The lcn-... id shown by 'pados node list'.")]
_WHEN_TO_ROTATE = ("The device still accepts its join code. Run 'pados node rotate' on the device if somebody else may have "
                   "the code, or if this computer will no longer be yours.")
_ERRORS = (DeviceError, NotConfirmed, PermissionError, OSError, ValueError)


def _show(document: Any) -> None:
    typer.echo(json.dumps(document, indent=2, ensure_ascii=False))


def _refuse(exc: Exception) -> typer.Exit:
    code = getattr(exc, "code", None)
    if not isinstance(code, str):
        code = str(exc) if isinstance(exc, PermissionError) and str(exc).isupper() else "DEVICE_DOCUMENT_INVALID"
    typer.echo(f"REFUSED {code}", err=True)
    return typer.Exit(1)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _directory(settings: Settings) -> Path:
    return (owner_directory(settings) / "device").resolve()


def _servers(settings: Settings, openai_url: str | None, test_model: bool) -> tuple[ModelServer, ...]:
    if test_model:
        return (TEST_SERVER,)
    found = [ModelServer("ollama", "ollama", settings.ollama_base_url)]
    if openai_url is not None:
        found.append(ModelServer("openai-local", "openai_compatible", openai_url))
    for server in found:
        if server.endpoint is None or not is_loopback_host(httpx.URL(server.endpoint).host):
            raise DeviceError("MODEL_SERVER_MUST_RUN_ON_THIS_COMPUTER")
    return tuple(found)


def _own_addresses() -> list[str]:
    """Private addresses this computer has, as a hint. Nothing is opened on them."""
    try:
        found = {str(item[4][0]) for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return []
    return sorted(item for item in found
                  if not is_loopback_host(item) and is_private_host(item, allow_lan=True, allow_overlay=True))


@node_app.command("init")
def node_init(
    name: Annotated[str, typer.Option("--name", help="How this computer is called in PADOS.")],
    address: Annotated[str, typer.Option("--address", help="This computer's own private address. Without it, only this computer can connect.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1024, max=65535)] = 8765,
    overlay: Annotated[bool, typer.Option("--overlay", help="Allow an overlay network address such as Tailscale (100.64.0.0/10).")] = False,
    model: Annotated[list[str] | None, typer.Option("--model", help="Offer only this model. Repeat for more than one.")] = None,
    openai_url: Annotated[str | None, typer.Option("--openai-url", help="An OpenAI-compatible server on this computer, e.g. http://127.0.0.1:52415.")] = None,
    test_model: Annotated[bool, typer.Option("--test-model", help="Offer a built-in stand-in instead of a real model, to try the connection.")] = False,
    code_file: Annotated[Path | None, typer.Option("--code-file", help="Write the join code to this new file instead of the screen.")] = None,
) -> None:
    """Set up THIS computer as a device and print the join code. Opens nothing: 'pados node serve' does."""
    settings = get_settings()
    try:
        plan = NodePlan(name, address, port, overlay, _servers(settings, openai_url, test_model), tuple(model or ()))
        config, code = init_node(_directory(settings), plan, now=_now)
        _show({"device": code.node_id, "address": config.endpoint, "certificate_sha256": code.fingerprint,
               "models": [item.backend_model for item in config.models],
               **({"note": "Only this computer can connect. For another computer, name one of its addresses with --address.",
                   "addresses_of_this_computer": _own_addresses()} if is_loopback_host(address) else {})})
        _give_code(code.encode(), code_file)
    except _ERRORS as exc:
        raise _refuse(exc) from None


def _give_code(code: str, code_file: Path | None) -> None:
    if code_file is not None:
        with os.fdopen(fs_security.create_private_file(code_file), "wb") as stream:
            stream.write(code.encode("ascii"))
        typer.echo("The join code is in the file. Delete the file after 'pados node add'.")
        return
    typer.echo("Join code for the home computer ('pados node add'). Keep it private, whoever has it can use this device:")
    typer.echo(code)
    typer.echo("Next, on this computer: pados node serve")


@node_app.command("code")
def node_code(code_file: Annotated[Path | None, typer.Option("--code-file")] = None) -> None:
    """Show the join code of THIS computer again. It is the same code: whoever had it can still use it.

    'pados node rotate' makes a new one and refuses the old one."""
    try:
        _give_code(join_code(_directory(get_settings()), now=_now).encode(), code_file)
    except _ERRORS as exc:
        raise _refuse(exc) from None


@node_app.command("rotate")
def node_rotate(code_file: Annotated[Path | None, typer.Option("--code-file")] = None) -> None:
    """Give THIS computer a new credential and certificate. The old join code stops working at once.

    Do this when a join code may have been seen by somebody else, and after a home computer was lost, sold or removed
    this device."""
    try:
        code = rotate_node(_directory(get_settings()), now=_now)
        _show({"device": code.node_id, "certificate_sha256": code.fingerprint, "old_join_code": "REFUSED_NOW",
               "next": ["on this computer: stop 'pados node serve' and start it again",
                        f"on the home computer: pados node remove {code.node_id}, pados node add, pados node authorize",
                        "approvals given before name the old certificate and no longer cover this device"]})
        _give_code(code.encode(), code_file)
    except _ERRORS as exc:
        raise _refuse(exc) from None


@node_app.command("serve")
def node_serve(
    config: Annotated[Path | None, typer.Option("--config", help="Node config (pados.compute-node.config.v1). Default: the one of 'pados node init'.")] = None,
) -> None:
    """Run this host as a device, on its configured loopback or private address only."""
    import uvicorn

    from pados.compute_node.host_resources import HostResources
    from pados.compute_node.service import NodeRuntime, create_node_app
    from pados.operability.log_settings import server_log

    settings = get_settings()
    path = config or _directory(settings) / CONFIG_NAME
    try:
        if not path.is_file():
            raise DeviceError("DEVICE_NOT_SET_UP")
        node_config = NodeConfig.model_validate(json.loads(path.read_text(encoding="utf-8")))
        validate_bind(node_config)
        options = server_options(node_config)
        runtime = NodeRuntime(node_config, resources=HostResources())
    except _ERRORS as exc:
        raise _refuse(exc) from None
    typer.echo(json.dumps({"node_id": runtime.identity.node_id, "endpoint": node_config.endpoint}))
    with server_log("node", settings):
        uvicorn.run(create_node_app(runtime), host=node_config.bind_host, port=node_config.port, log_level="warning",
                    server_header=False, **options)


@node_app.command("probe")
def node_probe(json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Look at every registered device now and record what was found."""
    from pados.compute_node.status import compute_nodes_status

    settings = get_settings()
    path = registry_path(settings)
    payload = compute_nodes_status(str(path) if path.is_file() else settings.compute_nodes_config, core_ready=False)
    payload.pop("core", None)
    if json_output:
        typer.echo(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for node in payload["nodes"]:
            typer.echo(f"{node['node_id']} {node['state']} {','.join(node['reasons'][:2])}")
        typer.echo(f"compute_nodes={payload['status']}")


def _read_code(code_file: str | None) -> str:
    """Never from the command line: other programs can read that, and shells keep it."""
    if code_file is None:
        return str(typer.prompt("Join code (not shown)", hide_input=True))
    if code_file == "-":
        return sys.stdin.read(MAX_CODE_CHARS + 1)
    with open(code_file, encoding="utf-8") as stream:
        return stream.read(MAX_CODE_CHARS + 1)


def _seen(evidence: dict[str, Any]) -> dict[str, Any]:
    descriptor = evidence.get("descriptor") or {}
    return {"reachable": evidence["reachable"], "identity_verified": evidence["identity_verified"],
            "state": evidence["state"], "reasons": evidence["reasons"], "models": available_models(evidence),
            "measured_resources": descriptor.get("measured_resources")}


@node_app.command("add")
def node_add(
    code_file: Annotated[str | None, typer.Option("--code-file", help="Read the join code from a file, or '-' for standard input. Default: ask.")] = None,
) -> None:
    """Register a device with its join code. It must be running. It may do nothing until it is authorized."""
    settings = get_settings()
    try:
        node, evidence = add_device(settings, decode_join_code(_read_code(code_file)))
        _show({"registered": node.node_id, "name": node.node_name, "address": node.endpoint, **_seen(evidence),
               "next": f"pados node authorize {node.node_id} --project <project id>"})
    except _ERRORS as exc:
        raise _refuse(exc) from None


def _project_ids(values: list[str]) -> tuple[str, ...]:
    try:
        return tuple(dict.fromkeys(str(UUID(item.strip())) for item in values))
    except ValueError:
        raise DeviceError("PROJECT_ID_REQUIRED") from None


@node_app.command("authorize")
def node_authorize(
    node_id: DeviceArgument,
    project: Annotated[list[str], typer.Option("--project", help="A project id. Repeat for more than one.")],
    model: Annotated[list[str] | None, typer.Option("--model", help="A model of the device. Default: those it offers now.")] = None,
) -> None:
    """Allow a device to work on INTERNAL data of the named projects with the named models."""
    settings = get_settings()
    try:
        projects = _project_ids(project)
        node, evidence = check_device(settings, node_id)
        models = tuple(model or available_models(evidence))
        if not models:
            raise DeviceError("DEVICE_NOT_VERIFIED")
        _show({"authorize": node.node_id, "name": node.node_name, "address": node.endpoint, "projects": projects,
               "models": models, "highest_classification": "INTERNAL", "replaces_projects": node.project_ids,
               "warning": "The text of the work leaves this computer and is processed on that device. "
                          "PADOS has not measured these models."})
        word = node.node_id[4:12]
        confirmed(f"Type {word} to authorize this device: ", word)
        allowed = authorize_device(settings, node_id, projects=projects, models=models, evidence=evidence)
        _show({"authorized": allowed.node_id, "projects": allowed.project_ids, "models": allowed.allowed_models})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@node_app.command("revoke")
def node_revoke(node_id: DeviceArgument) -> None:
    """Take the authorization away. Work it has now is ended there; the device stays in the list."""
    try:
        _show({"revoked": revoke_device(get_settings(), node_id).node_id, "note": _WHEN_TO_ROTATE})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@node_app.command("remove")
def node_remove(node_id: DeviceArgument) -> None:
    """Forget a device and its credential. Receipts of its work stay."""
    try:
        _show({"removed": remove_device(get_settings(), node_id).node_id, "note": _WHEN_TO_ROTATE})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@node_app.command("approval-line")
def node_approval_line(
    project: Annotated[str, typer.Option("--project", help="The project the work belongs to.")],
) -> None:
    """Print the end of the approval text of a Product Loop run that lets the project's devices do its work.

    Such a run always sends its text to a device, so the text says that. Work asked for on the page gets its own text by
    itself. An approval for a Product Loop run is written by whoever asks for it: without this end, no device gets it."""
    try:
        text = approval_notice(get_settings(), project_id=_project_ids([project])[0], request_id=None,
                               classification=DataClassification.PUBLIC, unconditional=True)
        if not text:
            raise DeviceError("NO_DEVICE_ALLOWED_FOR_PROJECT")
        typer.echo(text.strip("\n"))
    except _ERRORS as exc:
        raise _refuse(exc) from None


def _certificate(node: NodeRegistration) -> str:
    if not node.endpoint.startswith("https://"):
        return "NONE: plain http"
    return "PINNED" if node.tls_certificate else "NOT_PINNED: any certificate that this computer's system trusts is accepted"


@node_app.command("list")
def node_list() -> None:
    """The registered devices, what they may do, and when they last answered. Asks no device; see 'probe'."""
    from pados.compute_node.visibility import compute_node_visibility

    path = registry_path(get_settings())
    try:
        registered = {item.node_id: item for item in devices(load_registry(path))}
        view = compute_node_visibility(str(path)) if path.is_file() else {"nodes": []}
        _show({"devices": [{
            "node_id": item["node_id"], "name": item["node_name"], "address": registered[item["node_id"]].endpoint,
            "certificate": _certificate(registered[item["node_id"]]), "state": "STALE" if item["stale"] else item["state"], "last_seen": item["last_successful_check"],
            "authorized": item["authorized"], "projects": registered[item["node_id"]].project_ids,
            "models": registered[item["node_id"]].allowed_models}
            for item in view["nodes"] if item["node_id"] in registered]})
    except (*_ERRORS, ValidationError) as exc:
        raise _refuse(exc) from None
