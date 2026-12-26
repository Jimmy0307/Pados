# SPDX-License-Identifier: AGPL-3.0-only
"""Where every discovered local model stands on the way to being usable, and the exact next step.

Four separate steps, none of which follows from another: discovered, measured, registered, authorized. Measuring and
registering can be started from the page (``pados.model_measurements``) or by the shown command; authorizing is a
person's decision at the terminal and has only the command.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pados.compute_node.device_registry import load_registry, registry_path
from pados.config import Settings
from pados.local_intelligence.bench_tasks import BENCHMARK_VERSION
from pados.local_intelligence.benchmark import normalize_digest
from pados.local_intelligence.catalog_store import CatalogStoreError, ModelCatalogStore
from pados.local_intelligence.declared_identity import DECLARED_FAMILIES, identity_basis
from pados.local_intelligence.memory_basis import memory_view
from pados.local_intelligence.measurement import REPORT_FILE, REPORT_SCHEMA

MEASURE, REGISTER, AUTHORIZE, READY, BLOCKED = "MEASURE", "REGISTER", "AUTHORIZE", "READY", "BLOCKED"
MAX_REPORTS = 200


def measurements_dir(settings: Settings) -> Path:
    return Path(settings.providers_setup_path).resolve().parent / "measurements"


def reports(settings: Settings) -> list[dict[str, Any]]:
    """Finished measurements on this machine, newest first."""
    root = measurements_dir(settings)
    found: list[dict[str, Any]] = []
    for path in sorted(root.glob(f"*/{REPORT_FILE}"), key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_REPORTS]:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            if document["schema"] != REPORT_SCHEMA:
                continue
            artifact = document["profile"]["artifact"]
            found.append({"path": _shown_path(path), "profile_id": str(document["profile_id"]), "built_at": document["built_at"],
                          "model_ref": f"{artifact['runtime_family']}/{artifact['artifact_ref']}@{artifact['manifest_digest']}",
                          "kind": artifact["runtime_family"], "digest": artifact["manifest_digest"], "benchmark": document.get("benchmark"),
                          "runtime_version": document["profile"]["binding"]["runtime_version"]})
        except (OSError, ValueError, KeyError, TypeError):
            continue  # an unfinished or foreign directory is not a measurement
    return found


def earlier_permission(settings: Settings, model_ref: str) -> tuple[str, str]:
    """For how many projects exactly this model is authorized already (a number, or ``ALL``), and which permission that is
    (``0``, ``ALL``, or a digest of the projects). It takes effect again with the registration. Raises ``OSError`` or ``ValueError`` for a file that cannot be read."""
    projects = {project for node in load_registry(registry_path(settings)).nodes
                if node.authorized and model_ref in node.allowed_models for project in node.project_ids}
    if not projects or "*" in projects:
        return ("ALL", "ALL") if projects else ("0", "0")
    return str(len(projects)), hashlib.sha256("|".join(sorted(projects)).encode()).hexdigest()[:16]


def _with_permission(settings: Settings, step: dict[str, Any], measured: list[dict[str, Any]]) -> dict[str, Any]:
    if step["step"] != REGISTER:
        return step
    ref = next(item["model_ref"] for item in measured if item["profile_id"] == step["profile_id"])
    try:
        count, identity = earlier_permission(settings, ref)
        return {**step, "earlier_permission": count, "earlier_permission_id": identity}
    except (OSError, ValueError):
        return {**step, "earlier_permission": None, "earlier_permission_id": None}  # unknown; registering is then refused


def _shown_path(path: Path) -> str:
    """With ``~`` for the home folder: a paired browser sees this command and need not learn the account's name."""
    try:
        return str(Path("~") / path.relative_to(Path.home()))
    except ValueError:
        return str(path)


def _quoted(value: str) -> str:
    return f'"{value}"' if any(char in value for char in " &()~") else value


def _register(report: dict[str, Any]) -> dict[str, Any]:
    return {"step": REGISTER, "code": None, "profile_id": report["profile_id"],
            "command": f"pados model register {_quoted(report['path'])} --profile-id {report['profile_id']}"}


def _memories(settings: Settings) -> dict[str, dict[str, Any]]:
    """What each registered measurement says about memory, by its id. An unreadable catalog is reported elsewhere."""
    path = settings.model_catalog_path.strip()
    try:
        found = ModelCatalogStore(Path(path)).load().capability_profiles() if path and Path(path).exists() else ()
    except (CatalogStoreError, OSError, ValueError):
        return {}
    return {item.profile_id: memory_view(item) for item in found}


def _with_command(memory: dict[str, Any] | None, provider_id: str, model: str) -> dict[str, Any] | None:
    if memory is None:
        return None
    return {**memory, "command": f"pados model measure {provider_id} {_quoted(model)}" if memory["measure_again"] else None}


def next_step(provider_id: str, kind: str, runtime_version: str | None, row: dict[str, Any],
              measured: list[dict[str, Any]], *, doubtful: bool = False) -> dict[str, Any]:
    """The one thing to do next for a discovered model (a row of the provider diagnostics). ``doubtful``: its registered
    measurement holds the memory of the whole card, so a newer one is offered although the model is ready."""
    state, reasons = row["governance"], row.get("reasons") or []
    measure = f"pados model measure {provider_id} {_quoted(row['model'])}"
    digest = normalize_digest(row["digest"]) if row["digest"] is not None else None
    if state == "AUTHORIZED_AND_MEASURED":
        again = next((r for r in measured if r["benchmark"] == BENCHMARK_VERSION and r["kind"] == kind and r["digest"] == digest
                      and r["runtime_version"] == runtime_version), None) if doubtful else None
        return {"step": READY, "command": None, "code": None} if again is None else _register(again)
    if state == "MEASURED_NOT_AUTHORIZED":
        return {"step": AUTHORIZE, "command": f"pados model authorize {row['model_ref']} --project <project id>",
                "code": None}
    if row["digest"] is None:
        return {"step": BLOCKED, "command": None, "code": "MODEL_CONTEXT_WINDOW_NOT_DECLARED"
                if kind in DECLARED_FAMILIES else "MODEL_DIGEST_NOT_REPORTED"}
    if state == "MEASURED_NOT_APPLICABLE" and not {"RUNTIME_VERSION_NOT_MEASURED", "DEVICE_NOT_MEASURED"} & set(reasons):
        return {"step": BLOCKED, "command": None, "code": reasons[0] if reasons else "LIVE_BINDING_REFUSED"}
    # A report counts only for exactly this model on the runtime version that runs now.
    report = next((r for r in measured if r["kind"] == kind and r["digest"] == digest
                   and r["runtime_version"] == runtime_version and r["profile_id"] != row["profile_id"]), None)
    if report is not None:
        return _register(report)
    return {"step": MEASURE, "command": measure, "code": reasons[0] if reasons else None}


def model_rows(settings: Settings, views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every model the last diagnostics of each local provider found, with its state and next step."""
    measured, memories = reports(settings), _memories(settings)
    return [{**row, "memory": _with_command(memories.get(row["profile_id"]), view["provider_id"], row["model"]), "provider_id": view["provider_id"], "provider_kind": view["kind"], "provider_name": view["display_name"],
             "identity": identity_basis(view["kind"]), "checked_at": view["checked_at"],
             "next": _with_permission(settings, next_step(
                 view["provider_id"], view["kind"], view["reachability"].get("runtime_version"), row, measured,
                 doubtful=bool(memories.get(row["profile_id"], {}).get("measure_again"))), measured)}
            for view in views if view["enabled"] and view["kind"] != "enterprise_gateway" for row in view["models"]]
