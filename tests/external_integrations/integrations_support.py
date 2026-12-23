# SPDX-License-Identifier: AGPL-3.0-only
"""Shared pieces: filled-in templates, a remote configuration, and the acceptance script as a module."""
from __future__ import annotations

import importlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from pados.external_integrations.catalog import INTEGRATIONS
from pados.external_integrations.model import Integration, Template
from tests.remote.presence_support import SoftwareAuthenticator

ROOT = Path(__file__).resolve().parents[2]
BY_ID = {item.integration_id: item for item in INTEGRATIONS}
VALUES = {"tenant": "0f0f0f0f-1111-4222-8333-444444444444", "subject": "subject-1", "actor_id": "alice",
          "project_id": "11111111-1111-4111-8111-111111111111", "client_id": "client-1",
          "base_url": "https://gateway.example.com", "rp_id": "pados.example.com"}


def script(name: str = "external_acceptance") -> Any:
    folder = str(ROOT / "scripts" / "acceptance")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return importlib.import_module(name)


def template(item: Integration, template_id: str) -> Template:
    return next(found for found in item.templates if found.template_id == template_id)


def filled(item: Integration, template_id: str) -> str:
    """The template as the page fills it in: the typed value, else the example."""
    values = {field.name: VALUES.get(field.name) or field.value or field.example for field in item.fields}
    return re.sub(r"<([a-z_]+)>", lambda found: values.get(found[1], found[0]), template(item, template_id).text)


def filled_json(integration_id: str, template_id: str) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(filled(BY_ID[integration_id], template_id))
    return document


def remote_document(tmp_path: Path, **more: Any) -> dict[str, Any]:
    """The template of the page with the two marked values from the other steps."""
    document = filled_json("webauthn", "remote.json")
    actor = {**document["actors"][0], "credential_hash": "A" * 64,
             "presence_credentials": [SoftwareAuthenticator().descriptor("my-device")]}
    return {**document, "staging_root": str(tmp_path / "staging"), "ledger_path": str(tmp_path / "l.jsonl"),
            "actors": [actor], **more}


def write(path: Path, document: object) -> str:
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)
