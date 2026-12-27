# SPDX-License-Identifier: AGPL-3.0-only
"""A model on this computer: choose, measure, register, allow for projects, and name it for work."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from pados.cli.ai_setup.dialogue import Dialogue, LeftSetup
from pados.cli.ai_setup.projects import choose_projects, say_too_high
from pados.cli.ai_setup.work_model import OLLAMA, say_uses, set_work_model
from pados.cli.model import _authorized_projects, authorize_model, register_report
from pados.cli.model_measure import run_measurement
from pados.compute_node.device_registry import load_registry, registry_path
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.local_intelligence.measurement import directory_name
from pados.model_measurements.service import PHASES
from pados.providers.diagnostics import DETECTED_ID, ProviderDiagnostics
from pados.providers.setup import SetupError
from pados.runtime_plane.models import (
    AUTHORIZE,
    BLOCKED,
    MEASURE,
    READY,
    REGISTER,
    earlier_permission,
    measurements_dir,
    model_rows,
    reports,
)


def set_up_local(dialogue: Dialogue, settings: Settings) -> bool:
    """Whether PADOS has to be restarted for the result."""
    row = _choose(dialogue, settings)
    model = str(row["model"])
    ref = str(row["model_ref"]) if row["next"]["step"] in {AUTHORIZE, READY} else _measure_and_register(dialogue, settings, row)
    project_id = _allow(dialogue, settings, model, ref)
    say_uses(dialogue, settings, model, project_id)  # before the person decides whether it replaces another model for work
    changed = set_work_model(dialogue, settings, model)
    dialogue.say("done.local")
    return changed


def _provider_id(settings: Settings, diagnostics: ProviderDiagnostics) -> str:
    entries = [item for item, _ in diagnostics.providers(diagnostics.store.load()) if item.kind == OLLAMA]
    return next((item.provider_id for item in sorted(entries, key=lambda item: not item.enabled)), DETECTED_ID)


def _rows(settings: Settings) -> list[dict[str, Any]]:
    diagnostics = ProviderDiagnostics(settings)
    view = diagnostics.diagnose(_provider_id(settings, diagnostics))
    if view["reachability"]["state"] != "REACHABLE":
        code = str(view["reachability"]["code"])
        raise SetupError(code if code in {"PROVIDER_DISABLED", "DISCOVERY_LOOPBACK_ONLY"} else "UNREACHABLE")
    return model_rows(settings, [view])


def runs_in_the_cloud(model: str) -> bool:
    """Ollama lists models that its own cloud runs beside the local ones: ``name:cloud`` and ``name:size-cloud``."""
    return model.rpartition(":")[2] == "cloud" or model.endswith("-cloud")


def _choose(dialogue: Dialogue, settings: Settings) -> dict[str, Any]:
    dialogue.say("local.looking")
    rows = _rows(settings)
    if not rows:
        dialogue.say("local.none")
        raise LeftSetup
    states = ["CLOUD" if runs_in_the_cloud(str(row["model"])) else str(row["next"]["step"]) for row in rows]
    options = [f"{row['model']} - {dialogue.text(f'state.{state}')}" for row, state in zip(rows, states, strict=True)]
    while True:
        at = dialogue.choose("local.title", options)
        if states[at] not in {"CLOUD", BLOCKED}:
            return rows[at]
        dialogue.say("local.blocked", code=rows[at]["next"]["code"] or states[at])


def _measure_and_register(dialogue: Dialogue, settings: Settings, row: dict[str, Any]) -> str:
    """The reference of the registered model. A finished measurement stays when the person leaves after it."""
    step = row["next"]
    if step["step"] == MEASURE:
        path, profile_id = _measure(dialogue, settings, str(row["provider_id"]), str(row["model"]))
    else:
        assert step["step"] == REGISTER
        profile_id = str(step["profile_id"])
        path = Path(next(item["path"] for item in reports(settings) if item["profile_id"] == profile_id)).expanduser()
    ref = next(item["model_ref"] for item in reports(settings) if item["profile_id"] == profile_id)
    count, _ = earlier_permission(settings, ref)
    if count != "0" and not dialogue.agree("register.earlier.all" if count == "ALL" else "register.earlier", count=count):
        dialogue.say("refused")
        raise LeftSetup
    register_report(settings, path, profile_id)
    dialogue.say("registered")
    return str(ref)


def _measure(dialogue: Dialogue, settings: Settings, provider_id: str, model: str) -> tuple[Path, str]:
    if not dialogue.agree("measure.ask", model=model):
        dialogue.say("refused")
        raise LeftSetup
    dialogue.say("measure.started")

    def log(line: str) -> None:
        phase = line.removeprefix("phase ")
        if phase in PHASES:
            dialogue.say("measure.step", number=PHASES.index(phase) + 1, count=len(PHASES))

    out = measurements_dir(settings) / directory_name(provider_id, model)
    try:
        profile, report = run_measurement(settings, provider_id, model, out, log=log)
    except BaseException:  # also Ctrl+C: half a measurement is of no use to anybody
        shutil.rmtree(out, ignore_errors=True)
        raise
    dialogue.say("measure.done")
    return report, profile.profile_id


def _allow(dialogue: Dialogue, settings: Settings, model: str, ref: str) -> str:
    """Ask for the projects and for the permission; returns one project that the model may work for."""
    before = _authorized_projects(load_registry(registry_path(settings)), ref)
    chosen = choose_projects(dialogue, settings, before)
    if "*" in before or {item.project_id for item in chosen} <= set(before):
        dialogue.say("granted.already", model=model)
        return chosen[0].project_id
    names = dialogue.names([item.name for item in chosen])
    say_too_high(dialogue, chosen, DataClassification.INTERNAL)
    if not dialogue.agree("local.summary", model=model, projects=names):
        dialogue.say("refused")
        raise LeftSetup
    authorize_model(settings, ref, tuple(item.project_id for item in chosen))
    dialogue.say("granted", model=model, projects=names)
    return chosen[0].project_id
