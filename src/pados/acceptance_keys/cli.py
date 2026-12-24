# SPDX-License-Identifier: AGPL-3.0-only
"""``pados key list|confirm|revoke|reset``: the part of the security keys that only a person at a terminal may do.

These commands change the registry file themselves. No route of the API does what they do, so neither a web page, a
stolen browser session nor a program with the control token can make a key count.
"""
from __future__ import annotations

import json
from typing import Annotated, NoReturn

import typer

from pados.acceptance_keys.origins import own_origin
from pados.acceptance_keys.registry import KeyRecord, KeyRegistry, KeyStatus
from pados.acceptance_keys.service import KeyService
from pados.config import get_settings
from pados.identity.audit import AuditEvent, EventType, IdentityAudit
from pados.identity.errors import IdentityError
from pados.identity.person import NotConfirmed, confirmed

key_app = typer.Typer(no_args_is_help=True, help="Security keys (Windows Hello, a passkey, a USB key) that accept results.")
RESET_WORD = "RESET"
KeyId = Annotated[str, typer.Argument(help="The key id, as the Control Center or `pados key list` shows it.")]
_MESSAGES = {
    "A_PERSON_AT_A_TERMINAL_IS_REQUIRED": "Run this command yourself in a terminal window; it cannot be piped or scripted.",
    "CONFIRMATION_MISMATCH": "The text did not match, so nothing was changed. Run the command again.",
    "KEY_NOT_FOUND": "There is no such key. A new key waits 10 minutes; after that, register it again in the Control Center.",
    "KEY_NOT_PENDING": "This key is not waiting for a confirmation.",
    "KEY_LIMIT": "There are already 8 keys. Revoke one that you no longer use.",
    "KEY_REGISTRY_TAMPERED": "The key file was changed by something other than PADOS, so no key counts. If you do not know "
                             "why, look for the cause first; `pados key reset` starts again without keys.",
    "IDENTITY_STORE_INSECURE": "Other accounts can open the key file or its folder, so no key counts. Give the "
                               "access back to your account only, or run `pados key reset` to start again without keys.",
}


def _fail(code: str) -> NoReturn:
    typer.echo(f"{code}: {_MESSAGES[code]}" if code in _MESSAGES else code, err=True)
    raise typer.Exit(code=1)


def _service() -> KeyService:
    registry = KeyRegistry.at(get_settings().identity_store_dir)
    return KeyService(registry, IdentityAudit(registry.store.directory))


def _describe(key: KeyRecord) -> None:
    typer.echo(f"  Name:       {key.label}")
    typer.echo(f"  Key:        {key.key_id} ({key.status.value})")
    typer.echo(f"  Used at:    {key.rp_id}")
    typer.echo(f"  Registered: {key.registered_at.isoformat(timespec='seconds')} from {key.registered_from}")
    if key.synced:
        typer.echo("  This is a passkey that may be copied to other devices of the same account.")


@key_app.command("list")
def key_list(json_output: Annotated[bool, typer.Option("--json", help="Print one JSON document.")] = False) -> None:
    """Show every key. Never shows a check code."""
    try:
        keys = _service().registry.load()
    except IdentityError as exc:
        _fail(exc.code)
    if json_output:
        fields = {"key_id", "actor_id", "rp_id", "label", "status", "synced", "registered_at", "confirmed_at", "revoked_at"}
        typer.echo(json.dumps({"keys": [item.model_dump(mode="json", include=fields) for item in keys]}, indent=2))
        return
    if not keys:
        typer.echo(f"No key yet. Open {own_origin(get_settings())}/ui/operator.html#/identity and register one.")
    for item in keys:
        _describe(item)
        typer.echo("")


@key_app.command("confirm")
def key_confirm(key_id: KeyId) -> None:
    """Let a key that you just registered in the browser accept results."""
    service = _service()
    try:
        key = service.waiting(key_id)
        typer.echo("This key will be able to accept and reject results for you:")
        _describe(key)
        typer.echo("Continue only if you registered it yourself just now. The page that made it shows a check code.")
        login = confirmed("Type the check code from the page: ", key.check_code)
        service.confirm(key, login)
    except (IdentityError, NotConfirmed) as exc:
        _fail(exc.code)
    typer.echo(f"Confirmed. {key.label} can accept results now.")


@key_app.command("revoke")
def key_revoke(key_id: KeyId) -> None:
    """Take a key away for good, also the last one. Register a new key first to replace it."""
    service = _service()
    try:
        key = next((item for item in service.registry.load() if item.key_id == key_id), None)
        if key is None:
            raise IdentityError("KEY_NOT_FOUND")
        _describe(key)
        if key.status is not KeyStatus.REVOKED:
            confirmed("Type the key id to revoke this key for good: ", key.key_id)
            service.revoke(key.actor_id, key.key_id, at_terminal=True)
    except (IdentityError, NotConfirmed) as exc:
        _fail(exc.code)
    typer.echo("Revoked. To use the same device again, register it as a new key.")


@key_app.command("reset")
def key_reset() -> None:
    """Forget every key, for example after the key file was damaged. No result can be accepted until you register one."""
    service = _service()
    try:
        confirmed(f"Every key is forgotten, also the revoked ones. Type {RESET_WORD} to continue: ", RESET_WORD)
        with service.registry.replacing():
            with service.audit.granting(AuditEvent(EventType.KEY_REVOKED, reason="REGISTRY_RESET", actor_id="owner")):
                service.registry.save(())
    except (IdentityError, NotConfirmed) as exc:
        _fail(exc.code)
    typer.echo("Done. Register a key in the Control Center.")
