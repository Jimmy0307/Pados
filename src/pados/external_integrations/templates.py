# SPDX-License-Identifier: AGPL-3.0-only
"""The configuration to write for each integration, as text to copy.

``<name>`` is a value the person fills in on the page. A mark with a space in it (``<two words>``) stays in the copied
text on purpose: that value comes from another step. Secrets appear only as the NAME of an environment variable.
``tests/external_integrations/test_templates.py`` fills every template in and reads it with the product's own loader.
"""
from __future__ import annotations

import json
from typing import Any

from pados.external_integrations.model import InputField, Template

ENTRA_VARIABLE = "PADOS_OIDC_ENTRA_CLIENT_SECRET"
GOOGLE_VARIABLE = "PADOS_OIDC_GOOGLE_CLIENT_SECRET"
GATEWAY_VARIABLE = "PADOS_ENTERPRISE_GATEWAY_KEY"
API_VARIABLE = "PADOS_MODEL_API_KEY"
PRESENCE_MARK = "<from Register this device>"
PROOF_MARK = "<sha256 of the access proof>"

_PATH, _ROUTE, _NAME = r"[^\r\n<>\"]{2,300}", r"/[A-Za-z0-9._~/-]{1,199}", r"[A-Za-z0-9_.\[\]*-]{1,100}"
_GUID = r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_HTTPS = r"https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?"
FIELDS = {item.name: item for item in (
    InputField("tenant", "00000000-0000-0000-0000-000000000000", _GUID),
    InputField("client_id", "client-id-from-the-provider", r"[!-~]{1,256}"),
    InputField("origin", "http://127.0.0.1:8088", rf"{_HTTPS}|http://(127\.0\.0\.1|localhost)(:[0-9]{{1,5}})?",
               "http://127.0.0.1:8088"),
    InputField("config_folder", "/srv/pados/private", _PATH),
    InputField("actor_id", "alice", r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"),
    InputField("subject", "sub-from-the-server-log", r"[!-~]{1,255}"),
    InputField("project_id", "00000000-0000-0000-0000-000000000000", r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}"),
    InputField("base_url", "https://gateway.example.com", _HTTPS),
    InputField("health_path", "/health", _ROUTE),
    InputField("models_route", "/models", _ROUTE),
    InputField("models_path", "data", _NAME, "data"),
    InputField("id_field", "id", _NAME, "id"),
    InputField("chat_route", "/v1/chat/completions", _ROUTE),
    InputField("text_path", "choices[0].message.content", _NAME, "choices[0].message.content"),
    InputField("bind_host", "100.64.0.10", r"[0-9a-fA-F.:]{2,45}"),
    InputField("remote_folder", "/srv/pados/remote", _PATH),
    InputField("rp_id", "pados.example.com", r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?"),
    InputField("scanner_program", "/usr/bin/clamdscan", r"([A-Za-z]:[\\/]|/)[^\r\n<>\"]{1,300}"),
)}


def fields(*names: str) -> tuple[InputField, ...]:
    return tuple(FIELDS[name] for name in names)


def _json(template_id: str, document: dict[str, Any]) -> Template:
    return Template(template_id, "json", json.dumps(document, indent=2, ensure_ascii=False))


def _env(template_id: str, *lines: str) -> Template:
    return Template(template_id, "env", "\n".join(lines))


def _never_in_a_file(variable: str) -> str:
    return f"# Set {variable} only in the environment of the PADOS service. Never write its value into a file."


def sign_in(kind: str, variable: str) -> tuple[Template, ...]:
    provider: dict[str, Any] = {"id": kind, "kind": kind}
    issuer = "https://accounts.google.com"
    if kind == "entra":
        provider["tenant"] = "<tenant>"
        issuer = "https://login.microsoftonline.com/<tenant>/v2.0"
    provider |= {"client_id": "<client_id>", "client_secret_env": variable,
                 "redirect_uri": f"<origin>/identity/v1/oidc/{kind}/callback"}
    return (
        _json("oidc.json", {"schema": "pados.identity.oidc.v1", "post_login_redirect": "/operator.html",
                            "providers": [provider]}),
        _json("actors.json", {"schema": "pados.identity.actors.v1", "actors": [
            {"actor_id": "<actor_id>", "issuer": issuer, "subject": "<subject>",
             "project_roles": {"<project_id>": ["viewer"]}}]}),
        _env("settings", "PADOS_IDENTITY_SESSIONS_ENABLED=true", "PADOS_IDENTITY_OIDC_CONFIG=<config_folder>/oidc.json",
             "PADOS_IDENTITY_ACTORS_CONFIG=<config_folder>/actors.json", _never_in_a_file(variable)),
    )


def _contract(provider_id: str, variable: str, health: str, models: str, chat: str, **paths: str) -> dict[str, Any]:
    return {
        "schema_version": "pados.compute-node.gateway-contract.v1", "provider_id": provider_id,
        "base_url": "<base_url>", "auth": {"scheme": "bearer", "auth_ref": f"secretref://env/{variable}"},
        "health": {"route": {"method": "GET", "path": health}},
        "discovery": {"route": {"method": "GET", "path": models}, "models_path": paths["models_path"],
                      "id_field": paths["id_field"]},
        "chat": {"route": {"method": "POST", "path": chat},
                 "request_template": {"model": "{{model}}", "messages": "{{messages}}",
                                      "max_tokens": "{{max_output_tokens}}"},
                 "text_path": paths["text_path"]},
        "policy": {"max_classification": "PUBLIC", "execution_enabled": False},
    }


GATEWAY = (
    _json("gateway-contract.json", _contract("company-gateway", GATEWAY_VARIABLE, "<health_path>", "<models_route>",
                                             "<chat_route>", models_path="<models_path>", id_field="<id_field>",
                                             text_path="<text_path>")),
    _env("settings", _never_in_a_file(GATEWAY_VARIABLE)),
)
API_PROVIDER = (
    _json("api-contract.json", _contract("model-api", API_VARIABLE, "/v1/models", "/v1/models", "/v1/chat/completions",
                                         models_path="data", id_field="id", text_path="choices[0].message.content")),
    _env("settings", _never_in_a_file(API_VARIABLE)),
)
WEBAUTHN = (
    _json("remote.json", {
        "bind_host": "<bind_host>", "staging_root": "<remote_folder>/staging",
        "ledger_path": "<remote_folder>/ledger/intents.jsonl",
        "actors": [{"actor_id": "<actor_id>", "credential_hash": PROOF_MARK, "projects": ["<project_id>"],
                    "may_approve": True, "presence_credentials": [
                        {"credential_id": PRESENCE_MARK, "algorithm": -7, "public_key_cose": PRESENCE_MARK,
                         "label": "my-device"}]}],
        "presence": {"rp_id": "<rp_id>", "origins": ["https://<rp_id>"]}}),
    _env("settings", "PADOS_REMOTE_CONFIG=<config_folder>/remote.json"),
)
CLAMAV = (
    _env("settings", "PADOS_KNOWLEDGE_MALWARE_SCANNER=clamav:<scanner_program>"),
    _json("remote.json-part", {"malware_scanner": "clamav:<scanner_program>"}),
)
CORPUS = (
    _json("questions.json", {
        "questions": [{"question": "Which form do I need for a new supplier?", "expected": ["purchasing/suppliers.md"]}],
        "unanswerable": ["How do I bake bread?"]}),
)
