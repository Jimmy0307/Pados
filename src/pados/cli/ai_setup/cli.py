# SPDX-License-Identifier: AGPL-3.0-only
"""``pados ai setup``."""
from __future__ import annotations

import os
from typing import Annotated

import httpx
import typer
from sqlalchemy.exc import SQLAlchemyError

from pados.cli.ai_setup.cloud import set_up_cloud
from pados.cli.ai_setup.dialogue import Dialogue, Language, LeftSetup
from pados.cli.ai_setup.local import set_up_local
from pados.cli.ai_setup.texts import TEXTS
from pados.cli.model import _catalog_path, _missing_settings
from pados.cli.model_measure import MEMORY_REFUSED
from pados.compute_node.device_registry import registry_path
from pados.config import Settings, get_settings
from pados.identity.person import NotConfirmed, at_terminal
from pados.install.home import installed_home
from pados.providers.setup import SetupError
from pados.runtime_plane.reservations import ReservationRefused

ai_app = typer.Typer(no_args_is_help=True, help="Turn on AI step by step: a model of this computer or a cloud model.")
RESTART = 75  # mirrored by packages/cli/lib/commands/ai.js, which then stops and starts PADOS
CAN_RESTART = "PADOS_CLI_CAN_RESTART"
_WAYS = (("start.local", set_up_local), ("start.cloud", set_up_cloud))


@ai_app.callback()
def _ai() -> None:
    """Turn on AI step by step."""


@ai_app.command("setup")
def ai_setup(lang: Annotated[Language, typer.Option("--lang", help="zh-TW or en.")] = "zh-TW") -> None:
    """Choose a model and your projects by number. PADOS measures, registers and, after your yes, allows it.

    Needs you at a terminal window. You can leave at any step and run it again."""
    raise typer.Exit(run(Dialogue(lang), get_settings()))


def _with_documents(settings: Settings) -> Settings:
    """A checkout may name neither document yet; then this run uses the places where the commands write them."""
    return settings.model_copy(update={"model_catalog_path": str(_catalog_path(settings)),
                                       "compute_nodes_config": str(registry_path(settings))})


def run(dialogue: Dialogue, settings: Settings) -> int:
    # The server of an installation learns only at its start that the document of the permissions exists.
    first = installed_home() is not None and not settings.compute_nodes_config.strip()
    status, finished = _run(dialogue, settings, first)
    if first and not finished and registry_path(settings).is_file():  # the next run finds it and would not say so
        dialogue.say("restart.later")
    return status


def _run(dialogue: Dialogue, settings: Settings, first: bool) -> tuple[int, bool]:
    """The exit code, and whether the person came to the end."""
    try:
        if not at_terminal():
            raise NotConfirmed("A_PERSON_AT_A_TERMINAL_IS_REQUIRED")
        dialogue.say("start")
        way = _WAYS[dialogue.choose("start.title", [dialogue.text(key) for key, _ in _WAYS])][1]
        missing = tuple(_missing_settings(settings))
        return (_restart(dialogue) if way(dialogue, _with_documents(settings), missing) or first else 0), True
    except (LeftSetup, KeyboardInterrupt):
        dialogue.say("left")
        return 0, False
    except SQLAlchemyError:
        dialogue.say("error.DATABASE")
    except httpx.HTTPError:
        dialogue.say("error.UNREACHABLE")
    except (OSError, ValueError, RuntimeError, SetupError, ReservationRefused) as exc:
        _explain(dialogue, exc)
    return 1, False


def _explain(dialogue: Dialogue, exc: Exception) -> None:
    """Every refusal has a closed code. The text of an exception is never shown: it could name a file or an address."""
    code = str(getattr(exc, "code", type(exc).__name__))
    if code in MEMORY_REFUSED:
        dialogue.own(MEMORY_REFUSED[code][1 if dialogue.language == "zh-TW" else 0])
    elif f"error.{code}" in TEXTS:
        dialogue.say(f"error.{code}")
    else:
        dialogue.say("error.GATEWAY" if code.startswith("GATEWAY_") else "error.other", code=code)


def _restart(dialogue: Dialogue) -> int:
    if os.environ.get(CAN_RESTART) != "1" or not dialogue.agree("restart.ask"):
        dialogue.say("restart.later")
        return 0
    dialogue.say("restart.now")
    return RESTART
