# SPDX-License-Identifier: AGPL-3.0-only
"""A model on this computer: choose, measure, register, allow for projects, and name it for work."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from pados.cli.ai_setup.dialogue import Dialogue, LeftSetup, plain_name
from pados.cli.ai_setup.grants import conflict
from pados.cli.ai_setup.projects import choose_projects, project_names, within
from pados.cli.ai_setup.work_model import OLLAMA, lines_for_checkout, say_uses, set_work_model
from pados.cli.model import _authorized_projects, authorize_model, register_report
from pados.cli.model_measure import run_measurement
from pados.compute_node.device_registry import load_registry, registry_path
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.install.home import installed_home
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


def set_up_local(dialogue: Dialogue, settings: Settings, missing: tuple[str, ...]) -> bool:
    """Whether PADOS has to be restarted for the result. ``missing``: lines that the configuration of a checkout lacks."""
    row = _choose(dialogue, settings)
    model = str(row["model"])
    ref = str(row["model_ref"]) if row["next"]["step"] in {AUTHORIZE, READY} else _measure_and_register(dialogue, settings, row)
    project_id = _allow(dialogue, settings, model, ref)
    home = installed_home()
    lines = () if home else (*missing, *lines_for_checkout(settings, model))
    say_uses(dialogue, settings, model, project_id, later=bool(lines))  # before another model for work is replaced
    if lines:
        dialogue.lines("checkout.missing", lines)
        return False
    changed = home is not None and set_work_model(dialogue, home, model)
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


def _state(row: dict[str, Any]) -> str:
    model = str(row["model"])
    if not plain_name(model):
        return "NAME"
    return "CLOUD" if runs_in_the_cloud(model) else str(row["next"]["step"])


def _choose(dialogue: Dialogue, settings: Settings) -> dict[str, Any]:
    dialogue.say("local.looking")
    rows = _rows(settings)
    if not rows:
        dialogue.say("local.none")
        raise LeftSetup
    states = [_state(row) for row in rows]
    options = [f"{row['model']} - {dialogue.text(f'state.{state}')}" for row, state in zip(rows, states, strict=True)]
    while True:
        at = dialogue.choose("local.title", options)
        if states[at] not in {"CLOUD", "NAME", BLOCKED}:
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
    earlier = earlier_permission(settings, ref)
    if earlier[0] != "0" and not dialogue.agree("register.earlier", projects=dialogue.names(_earlier_projects(dialogue, settings, ref))):
        dialogue.say("refused")
        raise LeftSetup
    if earlier_permission(settings, ref) != earlier:  # not what the person was shown
        raise conflict()
    register_report(settings, path, profile_id)
    dialogue.say("registered")
    return str(ref)


def _earlier_projects(dialogue: Dialogue, settings: Settings, ref: str) -> list[str]:
    ids = {project for node in load_registry(registry_path(settings)).nodes
           if node.authorized and ref in node.allowed_models for project in node.project_ids}
    return sorted(project_names(dialogue, settings, ids).values())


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
    chosen = within(dialogue, choose_projects(dialogue, settings, before), DataClassification.INTERNAL)
    if "*" in before or {item.project_id for item in chosen} <= set(before):
        dialogue.say("granted.already", model=model)
        return chosen[0].project_id
    names = dialogue.names([item.name for item in chosen])
    if not dialogue.agree("local.summary", model=model, projects=names):
        dialogue.say("refused")
        raise LeftSetup
    authorize_model(settings, ref, tuple(item.project_id for item in chosen))
    dialogue.say("granted", model=model, projects=names)
    return chosen[0].project_id
