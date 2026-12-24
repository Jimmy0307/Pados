# SPDX-License-Identifier: AGPL-3.0-only
"""What a person still has to do after ``pados restore --activate`` on another computer.

Nothing that is a permission or a secret of one computer moves with a backup. The list is only words: it does nothing.
"""
from __future__ import annotations

from collections.abc import Mapping

from pados.install.envfile import PASSWORD_REF_KEY


def checklist(values: Mapping[str, str]) -> list[dict[str, str]]:
    """In the order in which it is needed. ``values`` is ``config/pados.env`` as it is now; no secret is read."""
    steps = [("DATABASE_PASSWORD", f"The database password is not in a backup. Here it comes from "
                                   f"{values.get(PASSWORD_REF_KEY) or 'the environment'}: set it on this computer.", "pados doctor"),
             ("START", "Start PADOS with the restored data and look at a few projects.", "pados up"),
             ("PAIRING", "Pair each browser and sign in again. Pairings of the old computer do not work here.", "pados device pair"),
             ("SECURITY_KEYS", "Register your security key again on the page This browser & devices. The keys that accept results "
                               "stay with the old computer, also Windows Hello.", "pados key list"),
             ("REMOTE_CONSOLE", "If you used the Remote console: set it up again here, with a new access code.",
              "pados remote init"),
             ("MODELS", "Connect, measure, register and authorize the models of this computer.", "pados model list"),
             ("DEVICES", "On each other computer that worked for the old one: make a new join code. This refuses the old one, "
                         "which the old computer still has. Stop and start its pados node serve.", "pados node rotate"),
             ("DEVICES_HERE", "Then add each of them here with its new code and authorize it for its projects. Approvals from "
                              "before do not cover it.", "pados node add"),
             ("API_KEYS", "Set the environment variables that hold API keys. Their values are not in a backup.", ""),
             ("OLD_COMPUTER", "Stop PADOS on the old computer, so that work goes on in one place only.", "pados down")]
    return [{"step": step, "text": text, "command": command} for step, text, command in steps]
