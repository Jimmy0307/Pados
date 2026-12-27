# SPDX-License-Identifier: AGPL-3.0-only
"""``pados provider-key``: the key of a cloud model in the key store of the operating system, instead of an environment variable.

The key is typed at the terminal and is never shown. No command prints a stored key.
"""
from __future__ import annotations

import getpass
import json
import sys
import warnings
from typing import Annotated, Any

import typer

from pados.enterprise.key_store import KeyStore, KeyStoreError, bound_address, checked_key, checked_name, issuer_address
from pados.enterprise.secrets import SecretValue
from pados.identity.person import NotConfirmed, at_terminal, confirmed

provider_key_app = typer.Typer(no_args_is_help=True, help="Keys of cloud models in the key store of this account.")
Name = Annotated[str, typer.Argument(help="The name the provider uses for its key, for example ACME_API_KEY. Not the key.")]
Address = Annotated[str | None, typer.Option("--for", help="The address of the provider, for example https://api.example.com. PADOS gives the "
                                                    "key to no other address.")]
Issuer = Annotated[str | None, typer.Option("--issuer", help="Instead of --for, for the secret of a sign-in service: its whole issuer, exactly as in "
                                            "the sign-in settings, for example https://accounts.google.com.")]
_HELP = {
    "PROVIDER_KEY_ADDRESS_INVALID": "Give the address of the provider as on the Models page, for example https://api.example.com. A key "
                                    "saved without one: delete it and save it again.",
    "PROVIDER_KEY_ONE_ADDRESS": "Give one of the two: --for ADDRESS for the key of a model, or --issuer ISSUER for the secret of a sign-in "
                                "service.",
    "KEY_STORE_NOT_ON_THIS_SYSTEM": "PADOS can use the key stores of Windows and of a Linux desktop. Here, set the environment variable "
                                    "of this name for the PADOS service instead.",
    "KEY_STORE_NO_SECRET_SERVICE": "PADOS found no Secret Service: it needs a desktop session and the program secret-tool (package "
                                   "libsecret-tools). A server without a desktop has none. PADOS does not write a key into a file "
                                   "instead: set the environment variable of this name for the PADOS service.",
    "KEY_STORE_NOT_AVAILABLE": "The key store did not answer for this account, or it is locked. Nothing is certain about this key: look "
                               "with pados provider-key list.",
    "KEY_STORE_INDEX_DAMAGED": "The list of names, key-names.json in the folder of PADOS, can not be read. It holds no key. Move it "
                               "away and save your keys again.",
    "PROVIDER_KEY_INVALID": "A key has no spaces and only plain characters. Copy it again.",
    "PROVIDER_KEYS_DIFFER": "The two entries were not the same. Nothing was saved.",
    "PROVIDER_KEY_ALREADY_SAVED": "A key with this name is saved. To replace it: pados provider-key rotate NAME",
    "PROVIDER_KEY_NOT_SAVED": "No key with this name is saved. To save one: pados provider-key set NAME --for ADDRESS",
    "PROVIDER_AUTH_ENV_NAME_INVALID": "Give the NAME of the key in capitals, for example ACME_API_KEY. If you typed the key itself, "
                                      "it is now in the history of your terminal: replace it at the provider.",
    "PROVIDER_AUTH_ENV_RESERVED": "This name belongs to a setting of PADOS. Choose another.",
    "A_PERSON_AT_A_TERMINAL_IS_REQUIRED": "Run this command yourself in a terminal window.",
}


def _show(document: dict[str, Any]) -> None:
    typer.echo(json.dumps(document, indent=2, ensure_ascii=False))


def _refuse(exc: KeyStoreError | NotConfirmed) -> typer.Exit:
    typer.echo(f"REFUSED {exc.code}", err=True)
    if exc.code in _HELP:
        typer.echo(_HELP[exc.code], err=True)
    return typer.Exit(1)


def _hidden(prompt: str) -> str:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)  # raised when the input would be visible
            return getpass.getpass(prompt, stream=sys.stderr)
    except (getpass.GetPassWarning, EOFError):
        raise NotConfirmed("A_PERSON_AT_A_TERMINAL_IS_REQUIRED") from None


def _typed_key(prompts: tuple[str, str] = ("Key (not shown): ", "Key again: ")) -> SecretValue:
    if not at_terminal():
        raise NotConfirmed("A_PERSON_AT_A_TERMINAL_IS_REQUIRED")
    first = SecretValue(checked_key(_hidden(prompts[0])))
    if _hidden(prompts[1]) != first.reveal():
        raise KeyStoreError("PROVIDER_KEYS_DIFFER")
    return first


def save_new_key(name: str, address: str, prompts: tuple[str, str]) -> str:
    """Ask for a new key and keep it for one address, which is returned. A saved key is never replaced here."""
    store, bound = KeyStore(), bound_address(address)
    if checked_name(name) in {item.name for item in store.names()}:
        raise KeyStoreError("PROVIDER_KEY_ALREADY_SAVED")
    store.save(name, _typed_key(prompts), bound)
    return bound


def _save(name: str, *, address: str | None) -> None:
    """``address`` None: replace the key and keep the address it is for."""
    store = KeyStore()
    try:
        saved = next((item for item in store.names() if item.name == checked_name(name)), None)
        if (saved is None) == (address is None):
            raise KeyStoreError("PROVIDER_KEY_ALREADY_SAVED" if saved else "PROVIDER_KEY_NOT_SAVED")
        bound = bound_address(saved.address if saved is not None else address or "")
        store.save(name, _typed_key(), bound)
        _show({"saved": name, "only_for": bound, "note": "An environment variable with this name is used first, if one is set."})
    except (KeyStoreError, NotConfirmed) as exc:
        raise _refuse(exc) from None


@provider_key_app.command("set")
def key_set(name: Name, address: Address = None, issuer: Issuer = None) -> None:
    """Save a new key for one address. You type it twice; it is not shown."""
    try:
        if (address is None) == (issuer is None):
            raise KeyStoreError("PROVIDER_KEY_ONE_ADDRESS")
        bound = bound_address(issuer_address(issuer) if issuer is not None else address or "")
    except KeyStoreError as exc:
        raise _refuse(exc) from None
    _save(name, address=bound)


@provider_key_app.command("rotate")
def key_rotate(name: Name) -> None:
    """Replace a saved key; the address it is for stays. The next call uses the new one. Take the old key back at the provider yourself."""
    _save(name, address=None)


@provider_key_app.command("list")
def key_list() -> None:
    """Names, addresses and times of the saved keys, never a key."""
    try:
        _show({"keys": [{"name": item.name, "only_for": item.address, "saved_at": item.saved_at.isoformat(timespec="seconds")} for item in KeyStore().names()]})
    except KeyStoreError as exc:
        raise _refuse(exc) from None


@provider_key_app.command("delete")
def key_delete(name: Name) -> None:
    """Delete a saved key after a typed confirmation."""
    store = KeyStore()
    try:
        if checked_name(name) not in {item.name for item in store.names()}:
            raise KeyStoreError("PROVIDER_KEY_NOT_SAVED")
        confirmed(f"Type {name} to delete this key: ", name)
        store.delete(name)
        _show({"deleted": name, "note": "The key still works at the provider until you take it back there."})
    except (KeyStoreError, NotConfirmed) as exc:
        raise _refuse(exc) from None
