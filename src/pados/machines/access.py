# SPDX-License-Identifier: AGPL-3.0-only
"""A person at a terminal lets PADOS sign in to one machine, and takes that back.

``allow`` writes one rule of the credential policy (``pados.machines.policy``). The rule names the machine as it was
shown: address, port, host key, account and credential reference. When one of them is different later, the rule does not
apply. An older rule of the same machine is shown and replaced, never added to; rules of other machines are not touched.

``allow`` asks the person itself, so no caller can write a rule without the typed words. Only the command line imports
this module (a test reads the source for it). PADOS stores no private key and does not open one: for ssh-agent it reads
one file whose name ends in ``.pub``.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.extensions.text import visible
from pados.identity.person import confirmed
from pados.machines.bootstrap import canonical_public_key
from pados.machines.errors import MachineError
from pados.machines.fsguard import read_owner_only_json, replace_owner_only
from pados.machines.identity import is_machine_id
from pados.machines.inventory import InventoryStore
from pados.machines.policy import CREDENTIAL_POLICY_SCHEMA, CredentialPolicy, agent_key_fingerprint, default_policy_path
from pados.machines.profile import AuthMethod, MachineProfile

LOCK_SECONDS = 5.0
MAX_PUBLIC_KEY_BYTES = 16 * 1024
_PREFIX = "CREDENTIAL_POLICY"
_PLAIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_PLAIN_PATH = re.compile(r"[A-Za-z0-9_.:/~+-]+")
_ENV_REF = "secretref://env/"
Show = Callable[[str], None]
# What a permission covers. A change of one of these while the person reads makes the answer worthless.
_SHOWN_FIELDS = ("machine_id", "host", "port", "username", "auth_method", "key_auth_method", "auth_ref", "host_public_key", "identity_alert")
WHAT_IT_ALLOWS = ("a sign-in test with 'pados machine test': connect, check the host key, sign in, disconnect. "
                  "In it no command runs on the machine, no file is copied and no password is used")


def command_name(profile: MachineProfile) -> str:
    """How a command names the machine. A name that a shell could act on is replaced by the id."""
    return profile.display_name if _PLAIN_NAME.fullmatch(profile.display_name) else profile.machine_id


def policy_option(policy_path: str | None) -> str:
    """The option that a hint must repeat. A path that a shell would read differently is replaced by a placeholder."""
    if not policy_path:
        return ""
    if any(ch in policy_path for ch in "\"'`$%!\n\r"):
        return " --credential-policy PATH/TO/POLICY.json"
    return f" --credential-policy {policy_path}" if _PLAIN_PATH.fullmatch(policy_path) else f' --credential-policy "{policy_path}"'


def _policy_place(store: InventoryStore, policy_path: str | None) -> tuple[Path, Path | None]:
    return (Path(policy_path), None) if policy_path else (default_policy_path(store.path), store.path.parent)


def _document(path: Path, root: Path | None) -> dict[str, Any]:
    """The policy as it is written, checked as a whole. A missing file allows nothing; an unreadable one is a refusal."""
    try:
        data = read_owner_only_json(path, _PREFIX, root)
    except MachineError as exc:
        if exc.code != f"{_PREFIX}_MISSING":
            raise
        return {"schema_version": CREDENTIAL_POLICY_SCHEMA, "machines": {}}
    CredentialPolicy.parse(data)
    return dict(data)


def _replace(path: Path, root: Path | None, machine_id: str, expected: Any, rule: dict[str, Any] | None,
             still: Callable[[], None] = lambda: None) -> None:
    """Change the rule of one machine, if it is still ``expected``. Every other entry is written back as it was read."""
    try:
        with store_lock(path, timeout=LOCK_SECONDS):
            still()
            document = _document(path, root)
            if document["machines"].get(machine_id) != expected:
                raise MachineError(f"{_PREFIX}_CHANGED_SINCE_SHOWN", machine_id=machine_id)
            others = {key: value for key, value in document["machines"].items() if key != machine_id}
            made = {**document, "machines": others if rule is None else {**others, machine_id: rule}}
            CredentialPolicy.parse(made)
            replace_owner_only(path, (json.dumps(made, indent=2) + "\n").encode("utf-8"), _PREFIX, root)
    except StoreLockTimeout:
        raise MachineError(f"{_PREFIX}_BUSY") from None
    except OSError:
        raise MachineError(f"{_PREFIX}_NOT_WRITTEN") from None


def _public_key(path: Path) -> str:
    """The one public key in a ``.pub`` file, without its comment, which often names a person and a computer."""
    if path.suffix != ".pub":
        raise MachineError("PUBLIC_KEY_FILE_MUST_END_IN_PUB")
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_PUBLIC_KEY_BYTES + 1)
    except OSError:
        raise MachineError("PUBLIC_KEY_FILE_UNAVAILABLE") from None
    parts = raw.decode("ascii", "replace").strip().split(maxsplit=2)
    if len(raw) > MAX_PUBLIC_KEY_BYTES or len(raw.splitlines()) != 1 or len(parts) < 2:
        raise MachineError("PUBLIC_KEY_INVALID")
    return canonical_public_key(f"{parts[0]} {parts[1]}")


def _credential(profile: MachineProfile, public_key: Path | None) -> dict[str, Any]:
    """The part of the rule that says with what PADOS may sign in."""
    method = profile.effective_auth_method
    if method is AuthMethod.OS_CREDENTIAL_REF:  # a permission that nothing can use would only look like one
        raise MachineError("OS_CREDENTIAL_REF_REQUIRES_HELPER", machine_id=profile.machine_id)
    if method is not AuthMethod.SSH_AGENT:
        if public_key is not None:
            raise MachineError("PUBLIC_KEY_ONLY_FOR_SSH_AGENT", machine_id=profile.machine_id)
        return {}
    if public_key is None:
        raise MachineError("PUBLIC_KEY_REQUIRED", machine_id=profile.machine_id)
    key = _public_key(public_key)
    return {"allowed_agent_key_fingerprints": [agent_key_fingerprint(key)], "agent_public_keys": [key]}


def _seen(profile: MachineProfile) -> tuple[Any, ...]:
    return tuple(getattr(profile, name) for name in _SHOWN_FIELDS)


def _readable(text: str) -> str:
    return "".join(ch if visible(ch) else json.dumps(ch)[1:-1] for ch in text)


def _uses(rule: dict[str, Any]) -> str:
    return ", ".join([*rule.get("allowed_auth_refs", ()), *rule.get("allowed_agent_key_fingerprints", ())])


def _described(profile: MachineProfile, rule: dict[str, Any], before: dict[str, Any] | None,
               policy_path: str | None = None) -> str:
    keys = rule.get("allowed_agent_key_fingerprints", ())
    source = f"the key {keys[0]} in your ssh-agent" if keys else "the key file that this reference names; ssh reads it, PADOS does not"
    lines = [
        "PADOS will be allowed to sign in to this machine:",
        f"  Machine:    {_readable(profile.display_name)} ({profile.machine_id})",
        f"  Address:    {profile.host} port {profile.port}",
        f"  Host key:   {profile.host_key_fingerprint}",
        f"  Account:    {profile.username}",
        f"  Credential: {profile.auth_ref} ({source})",
        f"  Allows:     {WHAT_IT_ALLOWS}.",
        "  Ends:       when the address, port, host key, account or credential reference changes, or with "
        f"'pados machine disallow {command_name(profile)}{policy_option(policy_path)}'."]
    if before is not None:
        lines.append(f"  Replaces:   the present rule for account {before['username']} with {_uses(before) or 'no credential'}")
    return "\n".join(lines)


def allow(store: InventoryStore, name_or_id: str, show: Show, *, public_key: Path | None = None,
          policy_path: str | None = None) -> MachineProfile:
    """Show what is allowed, take the typed words of a person at a terminal, and write the rule of this machine."""
    profile = store.load().find(name_or_id)
    if profile.identity_alert is not None:
        raise MachineError("MACHINE_HAS_IDENTITY_ALERT", machine_id=profile.machine_id)
    rule = {"username": profile.username, "allowed_auth_refs": [profile.auth_ref], **_credential(profile, public_key),
            "host": profile.host, "port": profile.port, "host_key_fingerprint": profile.host_key_fingerprint}
    path, root = _policy_place(store, policy_path)
    before = _document(path, root)["machines"].get(profile.machine_id)
    show(_described(profile, rule, before, policy_path))
    word = f"allow {profile.machine_id.removeprefix('mach-')[:8]}"
    confirmed(f"Type '{word}' to allow this: ", word)

    def still_the_same() -> None:
        now = next((item for item in store.load().machines if item.machine_id == profile.machine_id), None)
        if now is None or _seen(now) != _seen(profile):
            raise MachineError("MACHINE_CHANGED_SINCE_SHOWN", machine_id=profile.machine_id)

    _replace(path, root, profile.machine_id, before, rule, still_the_same)
    return profile


def disallow(store: InventoryStore, name_or_id: str, *, policy_path: str | None = None) -> str:
    """Take the permission away. It needs no confirmation, and works by id for a machine that is no longer listed."""
    machine_id = name_or_id if is_machine_id(name_or_id) else store.load().find(name_or_id).machine_id
    path, root = _policy_place(store, policy_path)
    before = _document(path, root)["machines"].get(machine_id)
    if before is None:
        raise MachineError(f"{_PREFIX}_NO_RULE", machine_id=machine_id)
    _replace(path, root, machine_id, before, None)
    return machine_id


def permission(store: InventoryStore, profile: MachineProfile, policy_path: str | None = None) -> str:
    """The code of the policy's answer for this machine now; empty when it is allowed. Uses no credential."""
    path, root = _policy_place(store, policy_path)
    try:
        CredentialPolicy.load(path, root=root).decide(profile)
    except MachineError as exc:
        return exc.code
    return ""


def has_rule(store: InventoryStore, machine_id: str) -> bool:
    path, root = _policy_place(store, None)
    try:
        return machine_id in _document(path, root)["machines"]
    except MachineError:
        return False


def next_step(profile: MachineProfile, code: str, policy_path: str | None = None) -> str:
    """What a person can do about the result ``code``, or nothing for a code that needs no step or is not known here."""
    name = command_name(profile)
    if code.startswith(_PREFIX):
        key = " --public-key PATH/TO/YOUR_KEY.pub" if profile.effective_auth_method is AuthMethod.SSH_AGENT else ""
        return (f"PADOS is not allowed to sign in to this machine as it is registered now.\n"
                f"Next: pados machine allow {name}{key}{policy_option(policy_path)}")
    variable = profile.auth_ref.removeprefix(_ENV_REF)
    return {
        "MACHINE_ONLINE": "PADOS signed in and disconnected. Nothing else is needed.",
        "AUTH_REF_UNAVAILABLE": f"Next: set the environment variable {variable} to the path of the key file, then test again."
                                if variable != profile.auth_ref else "Next: PADOS cannot resolve this reference; use secretref://env/NAME.",
        "AUTH_REF_RESOLUTION_INVALID": f"Next: {variable} must hold a path without spaces, quotes or % signs.",
        "SSH_AGENT_UNAVAILABLE": "Next: start ssh-agent, add your key with ssh-add, and set SSH_AUTH_SOCK in this terminal, then test again.",
        "OS_CREDENTIAL_REF_REQUIRES_HELPER": "PADOS cannot use a credential of the system yet. Register the machine with ssh-key or ssh-agent.",
        "MACHINE_AUTH_REQUIRED": f"The machine refused the key. Next: add the public key to authorized_keys of {profile.username} on the machine, "
                                 "then test again.",
        "HOST_KEY_MISMATCH": "The machine shows another host key than the one you registered. Do not sign in to it. Compare its fingerprint "
                             "at the machine itself; if it was installed again, remove it here and add it with the new one.",
        "HOST_KEY_NOT_VERIFIED": "The machine showed no host key. Next: check that its SSH service runs, then test again.",
        "MACHINE_UNREACHABLE": "The machine did not answer. Next: check that it is on and that its SSH service runs, then test again.",
    }.get(code, "")
