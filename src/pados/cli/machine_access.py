# SPDX-License-Identifier: AGPL-3.0-only
"""``pados machine allow`` and ``pados machine disallow``: the permission to sign in to a registered machine."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from pados.identity.person import NotConfirmed
from pados.machines import access
from pados.machines.errors import MachineError
from pados.machines.inventory import InventoryStore
from pados.machines.profile import MachineProfile
from pados.operability.say import say

Name = Annotated[str, typer.Argument(help="Display name or machine id.")]
Policy = Annotated[str | None, typer.Option(
    "--credential-policy", help="Owner-only credential policy file (default: next to the inventory).")]
_HELP = {
    "A_PERSON_AT_A_TERMINAL_IS_REQUIRED": "Run this command yourself in a terminal window.",
    "PUBLIC_KEY_REQUIRED": "This machine uses ssh-agent. Say which key of the agent PADOS may use: --public-key PATH/TO/YOUR_KEY.pub",
    "PUBLIC_KEY_FILE_MUST_END_IN_PUB": "Name the public key file, which ends in .pub. PADOS does not open a private key.",
    "PUBLIC_KEY_INVALID": "The file must hold one ed25519, ecdsa or rsa public key on one line.",
    "OS_CREDENTIAL_REF_REQUIRES_HELPER": "PADOS cannot use a credential of the system yet. Register the machine with ssh-key or ssh-agent.",
    "MACHINE_HAS_IDENTITY_ALERT": "The machine showed another host key than the one you registered. Compare its fingerprint at the machine "
                                  "itself, then remove it here and add it again.",
    "MACHINE_CHANGED_SINCE_SHOWN": "The machine was changed while you read. Nothing was allowed. Run the command again.",
    "CREDENTIAL_POLICY_CHANGED_SINCE_SHOWN": "The rule was changed while you read. Nothing was allowed. Run the command again.",
    "CREDENTIAL_POLICY_INVALID": "The policy file cannot be read, so it was not changed. Repair or remove it, then run the command again.",
}


def _refuse(exc: MachineError | NotConfirmed) -> typer.Exit:
    typer.echo(f"REFUSED {exc.code}", err=True)
    if exc.code in _HELP:
        typer.echo(_HELP[exc.code], err=True)
    return typer.Exit(1)


def _test_it(profile: MachineProfile, policy_path: str | None) -> str:
    return f"Next: pados machine test {access.command_name(profile)}{access.policy_option(policy_path)}"


def say_next(store: InventoryStore, name_or_id: str, code: str | None = None, policy_path: str | None = None) -> None:
    """After ``machine add`` (no ``code``: what the policy says) and ``machine test`` (its result): what a person does next."""
    try:
        profile = store.load().find(name_or_id)
        found = access.permission(store, profile, policy_path) if code is None else code
    except MachineError:
        return
    text = access.next_step(profile, found, policy_path) if found else _test_it(profile, policy_path)
    if text:
        say(text)


def say_permission_left(store: InventoryStore, machine_id: str) -> None:
    """After ``machine remove``: the inventory and the permission are two files."""
    if access.has_rule(store, machine_id):
        typer.echo(f"The permission to sign in is still written down. To remove it too: pados machine disallow {machine_id}")


def register_access_commands(machine_app: typer.Typer, store: Callable[[], InventoryStore]) -> None:
    @machine_app.command("allow")
    def machine_allow(
        name: Name,
        public_key: Annotated[Path | None, typer.Option(
            "--public-key", help="For ssh-agent: the .pub file of the one key PADOS may use.")] = None,
        credential_policy: Policy = None,
    ) -> None:
        """Let PADOS sign in to this machine as it is registered now. You confirm it by typing at this terminal."""
        try:
            profile = access.allow(store(), name, say, public_key=public_key, policy_path=credential_policy)
        except (MachineError, NotConfirmed) as exc:
            raise _refuse(exc) from None
        say(f"Allowed. {_test_it(profile, credential_policy)}")

    @machine_app.command("disallow")
    def machine_disallow(name: Name, credential_policy: Policy = None) -> None:
        """Take that permission back. The machine stays registered."""
        try:
            machine_id = access.disallow(store(), name, policy_path=credential_policy)
        except MachineError as exc:
            raise _refuse(exc) from None
        typer.echo(f"disallowed={machine_id}\nPADOS no longer signs in to this machine.")
