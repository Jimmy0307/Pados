# SPDX-License-Identifier: AGPL-3.0-only
"""The model for summaries and other work: ``PADOS_CHAT_PROVIDER`` and ``PADOS_CHAT_MODEL``.

AI Chat finds every authorized model by itself. The kinds of work take the model that these two settings name, and
without them they answer ``LOCAL_MODEL_NOT_READY`` although the model is measured and authorized.
"""
from __future__ import annotations

import os

import typer

from pados.cli.ai_setup.dialogue import Dialogue
from pados.config import Settings
from pados.install.config_edit import update_config
from pados.install.envfile import read_config
from pados.install.home import config_file, installed_home
from pados.providers.execution_binding import (
    MEASURED_INELIGIBLE,
    ExecutionBindingRefused,
    ExecutionIntent,
    resolve_bound_execution,
)

PROVIDER, MODEL = "PADOS_CHAT_PROVIDER", "PADOS_CHAT_MODEL"
OLLAMA = "ollama"


def with_model(settings: Settings, model: str) -> Settings:
    return settings.model_copy(update={"chat_provider": OLLAMA, "chat_model": model})


def set_work_model(dialogue: Dialogue, settings: Settings, model: str) -> bool:
    """Whether a setting was changed, which counts after a restart."""
    wanted = {PROVIDER: OLLAMA, MODEL: model}
    home = installed_home()
    if home is None:
        if (settings.chat_provider.strip().casefold(), settings.chat_model) != (OLLAMA, model):
            dialogue.say("work.checkout")
            for name, value in wanted.items():
                typer.echo(f"  {name}={value}")
        return False
    stored = read_config(config_file(home))
    if {name: stored.get(name, "") for name in wanted} == wanted:
        dialogue.say("work.same", model=model)
        _say_override(dialogue, stored, wanted)
        return False
    if (before := stored.get(MODEL, "")) and before != model and not dialogue.agree("work.replace", before=before, model=model):
        dialogue.say("refused")
        return False
    update_config(home, wanted)
    dialogue.say("work.set", model=model)
    _say_override(dialogue, stored, wanted)
    return True


def _overrides(stored: dict[str, str], wanted: dict[str, str]) -> list[str]:
    """Settings that this process has from its environment and not from the file: the environment wins at every start."""
    return [name for name, value in wanted.items()
            if name in os.environ and os.environ[name] not in {value, stored.get(name)}]


def _say_override(dialogue: Dialogue, stored: dict[str, str], wanted: dict[str, str]) -> None:
    if names := _overrides(stored, wanted):
        dialogue.say("work.override", names=dialogue.names(names))


def say_uses(dialogue: Dialogue, settings: Settings, model: str, project_id: str) -> None:
    """What this model may do now, asked from the same check that every call goes through."""
    for intent in (ExecutionIntent.TEXT_CHAT, ExecutionIntent.STRUCTURED_OUTPUT):
        use = dialogue.text(f"use.{intent.value}")
        try:
            resolve_bound_execution(with_model(settings, model), intent, project_id=project_id)
            dialogue.say("use.yes", use=use)
        except ExecutionBindingRefused as exc:
            dialogue.say("use.weak" if exc.refusal.code == MEASURED_INELIGIBLE else "use.no", use=use, code=exc.refusal.code)
