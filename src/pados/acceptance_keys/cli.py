# SPDX-License-Identifier: AGPL-3.0-only
"""``pados key list|confirm|revoke|reset``: the part of the security keys that only a person at a terminal may do.

These commands change the registry file themselves. No route of the API does what they do, so a web page, a stolen
browser session or a program that only has the control token cannot make a key count. They do not stop a program that
already runs under the person's own account: it can open a console, type there and write the same files. What it cannot
do is sign with a key that counts, and therefore ``confirm`` gives only the first key and ``reset`` leaves none.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from pados.acceptance_keys.by_hand import revoked_records
from pados.acceptance_keys.origins import own_origin
from pados.acceptance_keys.registry import KeyRecord, KeyRegistry, KeyStatus
from pados.acceptance_keys.service import KeyService
from pados.config import get_settings
from pados.identity.audit import IdentityAudit
from pados.identity.errors import KEY_NEEDS_ACTIVE_KEY, IdentityError
from pados.identity.person import NotConfirmed, confirmed
from pados.remote.config import RemoteConfig

key_app = typer.Typer(no_args_is_help=True, help="Security keys (Windows Hello, a passkey, a USB key) that accept results.")
RESET_WORD = "RESET"
KeyId = Annotated[str, typer.Argument(help="The key id, as the Control Center or `pados key list` shows it.")]
_MESSAGES = {
    "A_PERSON_AT_A_TERMINAL_IS_REQUIRED": "Run this command yourself in a terminal window; it cannot be piped or scripted.",
    "CONFIRMATION_MISMATCH": "The text did not match, so nothing was changed. Run the command again.",
    "KEY_NOT_FOUND": "There is no such key. A new key waits 10 minutes; after that, register it again in the Control Center.",
    "KEY_NOT_PENDING": "This key is not waiting for a confirmation.",
    "KEY_NEEDS_ACTIVE_KEY": "You already have a key, so a new one is approved with it: open the security keys in the "
                            "Control Center. If you lost every key, `pados key reset` revokes them all and you start again.",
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
    typer.echo(f"  Acts as:    {key.actor_id}")
    typer.echo(f"  Used at:    {key.rp_id}")
    typer.echo(f"  Registered: {key.registered_at.isoformat(timespec='seconds')} from {key.registered_from}")
    if key.synced:
        typer.echo("  This is a passkey that may be copied to other devices of the same account.")


def _others(waiting: tuple[KeyRecord, ...]) -> None:
    if len(waiting) < 2:
        return
    typer.echo(f"\nAttention: {len(waiting)} keys wait. If you did not make all of them, somebody else uses your browser session:")
    for item in waiting:
        typer.echo(f"  {item.key_id}  {item.registered_at.isoformat(timespec='seconds')}  {item.label}")
    typer.echo("")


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
    """Let your first key accept results. Every further key is approved with a key you have, in the Control Center."""
    service = _service()
    try:
        key = service.waiting(key_id)
        if any(item.status is KeyStatus.ACTIVE for item in service.registry.load()):
            raise IdentityError(KEY_NEEDS_ACTIVE_KEY)  # `confirm` below refuses it too; this only spares the typing
        typer.echo("This key will be able to accept and reject results for you:")
        _describe(key)
        _others(service.all_waiting())
        typer.echo("Continue only if you registered it yourself just now. The page that made it shows a check code.")
        login = confirmed("Type the check code from the page: ", key.check_code)
        service.confirm(key, login)
    except (IdentityError, NotConfirmed) as exc:
        _fail(exc.code)
    typer.echo(f"Confirmed. {key.label} can accept results now.")


@key_app.command("revoke")
def key_revoke(key_id: KeyId) -> None:
    """Take a key away for good, also the last one."""
    service = _service()
    try:
        key = next((item for item in service.registry.load() if item.key_id == key_id), None)
        if key is None:
            raise IdentityError("KEY_NOT_FOUND")
        _describe(key)
        if key.status is not KeyStatus.REVOKED:
            confirmed("Type the key id to revoke this key for good: ", key.key_id)
            service.revoke(key.actor_id, key.key_id)
    except (IdentityError, NotConfirmed) as exc:
        _fail(exc.code)
    typer.echo("Revoked. To use the same device again, register it as a new key.")


def _kind(error: Exception) -> str:
    """The code of the error or its class. Never its text, which can hold a part of the file."""
    text = str(error)
    return text if isinstance(error, ValueError) and re.fullmatch(r"[A-Z][A-Z0-9_]+", text) else type(error).__name__


def _by_hand(service: KeyService, path: Path) -> tuple[tuple[KeyRecord, ...] | None, str]:
    """The keys in ``remote.json`` as revoked records, or ``None`` and what to do. Whatever is wrong with that file, the reset goes on."""
    try:
        config = RemoteConfig.load(str(path))  # as the Remote console does
    except Exception as error:
        return None, (f"Its error: {_kind(error)}. The Remote console does not start with this file. Repair it, then run this command "
                      "again before you use the console.")
    try:
        return revoked_records(config, service.registry.clock()), ""
    except Exception as error:
        return None, (f"Its error: {_kind(error)}. The Remote console can start with this file, so those keys still count there. Take "
                      "presence_credentials out of it now.")


@key_app.command("reset")
def key_reset() -> None:
    """Revoke every key, after all were lost or the key file was damaged. Then register a first key again."""
    service, path = _service(), get_settings().remote_config
    by_hand, advice = _by_hand(service, Path(path)) if path else ((), "")
    if by_hand is None:
        typer.echo(f"Attention: the keys in {path} (presence_credentials) cannot be read. They are not revoked by this command. {advice}")
    try:
        confirmed(f"Every other key is revoked for good. Type {RESET_WORD} to continue: " if by_hand is None else
                  f"Every key is revoked for good, also those of the Remote console. Type {RESET_WORD} to continue: ", RESET_WORD)
        service.reset(by_hand or ())
    except (IdentityError, NotConfirmed) as exc:
        _fail(exc.code)
    if by_hand is None:
        typer.echo(f"Done, except for keys in {path}. {advice}")
        return
    typer.echo("Done. No key counts now. Register a key in the Control Center and confirm it here.")
