# SPDX-License-Identifier: AGPL-3.0-only
"""``pados machine allow`` and ``disallow``: a person at a terminal writes the credential policy, for the machine as shown."""
from __future__ import annotations

import ast
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from machine_support import FakeProbe, enroll, host_key, lan, user_public_key
from typer.testing import CliRunner

import pados
import pados.machines.ssh as ssh_module
from pados.cli.main import app
from pados.config import get_settings
from pados.connectivity.storage import store_lock
from pados.identity import person
from pados.machines import access
from pados.machines.errors import MachineError
from pados.machines.inventory import InventoryStore
from pados.machines.policy import CREDENTIAL_POLICY_SCHEMA, CredentialPolicy, agent_key_fingerprint, default_policy_path
from pados.machines.profile import AuthMethod, MachineProfile, validated

CLI = CliRunner()
KEY_REF = "secretref://env/PADOS_MAC_KEY"
OTHER = "mach-" + "a" * 20
OTHER_RULE = {"username": "someone", "allowed_auth_refs": ["secretref://env/OTHER_KEY"]}


@pytest.fixture(autouse=True)
def _place(store: InventoryStore, probe: FakeProbe, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("PADOS_MACHINES_CONFIG", str(store.path))
    monkeypatch.setattr(ssh_module, "OpenSshProbe", lambda **_: probe)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def typing(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def types(words: str | None = None, before: Callable[[], object] = lambda: None) -> None:
        def typed(prompt: str) -> str:
            before()
            return words if words is not None else prompt.split("'")[1]

        monkeypatch.setattr(person, "_at_terminal", lambda: True)
        monkeypatch.setattr(person, "_typed", typed)
        monkeypatch.setattr(person, "_account", lambda: "someone")

    return types


def _policy_path(store: InventoryStore) -> Path:
    return default_policy_path(store.path)


def _stored(store: InventoryStore) -> dict[str, Any]:
    return dict(json.loads(_policy_path(store).read_text(encoding="utf-8")))


def _write(store: InventoryStore, machines: dict[str, Any]) -> bytes:
    path = _policy_path(store)
    path.write_text(json.dumps({"schema_version": CREDENTIAL_POLICY_SCHEMA, "machines": machines}), encoding="utf-8")
    path.chmod(0o600)
    return path.read_bytes()


def _key_machine(store: InventoryStore, probe: FakeProbe) -> MachineProfile:
    return enroll(store, probe, auth="ssh-key", auth_ref=KEY_REF)


def _changed(profile: MachineProfile, **change: Any) -> MachineProfile:
    return validated(MachineProfile, {**profile.model_dump(), **change}, prefix="MACHINE_PROFILE")


def _code(profile: MachineProfile, store: InventoryStore) -> str:
    try:
        CredentialPolicy.load(_policy_path(store)).decide(profile)
    except MachineError as exc:
        return exc.code
    return "ALLOWED"


def test_a_person_allows_exactly_the_machine_that_was_shown(store: InventoryStore, probe: FakeProbe,
                                                            typing: Callable[..., None]) -> None:
    profile = _key_machine(store, probe)
    typing()
    result = CLI.invoke(app, ["machine", "allow", "Mac"])
    assert result.exit_code == 0, result.output
    for shown in ("Mac", profile.machine_id, f"{lan(20)} port 22", profile.host_key_fingerprint, "operator", KEY_REF,
                  "no command runs on the machine", "pados machine test Mac"):
        assert shown in result.output, shown
    assert _stored(store)["machines"] == {profile.machine_id: {
        "username": "operator", "allowed_auth_refs": [KEY_REF], "host": lan(20), "port": 22,
        "host_key_fingerprint": profile.host_key_fingerprint}}
    assert _code(profile, store) == "ALLOWED"


@pytest.mark.parametrize(("change", "code"), [
    ({"host": lan(21)}, "CREDENTIAL_POLICY_MACHINE_CHANGED"), ({"port": 2222}, "CREDENTIAL_POLICY_MACHINE_CHANGED"),
    ({"username": "root"}, "CREDENTIAL_POLICY_USERNAME_MISMATCH"),
    ({"auth_ref": "secretref://env/ANOTHER_KEY"}, "CREDENTIAL_POLICY_REF_NOT_ALLOWED"),
    ({"host_public_key": host_key("new").openssh(), "host_key_fingerprint": host_key("new").fingerprint,
      "machine_id": host_key("new").machine_id}, "CREDENTIAL_POLICY_NO_RULE"),
], ids=["address", "port", "account", "reference", "host-key"])
def test_the_permission_ends_when_the_machine_changes(store: InventoryStore, probe: FakeProbe, typing: Callable[..., None],
                                                      change: dict[str, Any], code: str) -> None:
    profile = _key_machine(store, probe)
    typing()
    assert CLI.invoke(app, ["machine", "allow", "Mac"]).exit_code == 0
    assert _code(_changed(profile, **change), store) == code


def test_a_rule_names_the_whole_machine_or_nothing_of_it(store: InventoryStore, probe: FakeProbe) -> None:
    """Half a binding would look like a limit and be none; a rule that a person wrote by hand without one still counts."""
    profile = _key_machine(store, probe)
    plain = {"username": "operator", "allowed_auth_refs": [KEY_REF]}
    _write(store, {profile.machine_id: plain})
    assert _code(profile, store) == "ALLOWED"
    _write(store, {profile.machine_id: {**plain, "host": lan(20)}})
    assert _code(profile, store) == "CREDENTIAL_POLICY_INVALID"
    _write(store, {profile.machine_id: {**plain, "host": lan(20), "port": 22, "host_key_fingerprint": host_key("x").fingerprint}})
    assert _code(profile, store) == "CREDENTIAL_POLICY_MACHINE_CHANGED"


def test_other_entries_stay_as_they_are_and_an_older_rule_is_shown_and_replaced(
        store: InventoryStore, probe: FakeProbe, typing: Callable[..., None]) -> None:
    profile = _key_machine(store, probe)
    older = {"username": "operator", "allowed_auth_refs": [KEY_REF, "secretref://env/OLD_KEY"]}
    _write(store, {OTHER: OTHER_RULE, profile.machine_id: older})
    typing()
    result = CLI.invoke(app, ["machine", "allow", "mac"])
    assert result.exit_code == 0 and "secretref://env/OLD_KEY" in result.output  # what the new rule takes away is shown
    machines = _stored(store)["machines"]
    assert machines[OTHER] == OTHER_RULE and machines[profile.machine_id]["allowed_auth_refs"] == [KEY_REF]
    assert CLI.invoke(app, ["machine", "disallow", "Mac"]).exit_code == 0
    assert _stored(store)["machines"] == {OTHER: OTHER_RULE}
    again = CLI.invoke(app, ["machine", "disallow", "Mac"])
    assert again.exit_code == 1 and "CREDENTIAL_POLICY_NO_RULE" in again.output


def test_without_a_terminal_or_the_exact_words_nothing_is_written(store: InventoryStore, probe: FakeProbe,
                                                                  typing: Callable[..., None]) -> None:
    profile = _key_machine(store, probe)
    word = f"allow {profile.machine_id[5:13]}"
    piped = CLI.invoke(app, ["machine", "allow", "Mac"], input=word + "\n")
    assert piped.exit_code == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in piped.output
    assert CLI.invoke(app, ["machine", "allow", "Mac", "--yes"]).exit_code == 2  # there is no such option
    typing("yes")
    wrong = CLI.invoke(app, ["machine", "allow", "Mac"])
    assert wrong.exit_code == 1 and "CONFIRMATION_MISMATCH" in wrong.output
    assert not _policy_path(store).exists()


def test_a_machine_or_rule_that_changes_while_it_is_read_is_not_allowed(store: InventoryStore, probe: FakeProbe,
                                                                        typing: Callable[..., None]) -> None:
    profile = _key_machine(store, probe)
    typing(before=lambda: store.update(lambda now: now.replacing(_changed(profile, host=lan(77)))))
    moved = CLI.invoke(app, ["machine", "allow", "Mac"])
    assert moved.exit_code == 1 and "MACHINE_CHANGED_SINCE_SHOWN" in moved.output and not _policy_path(store).exists()
    typing(before=lambda: _write(store, {profile.machine_id: OTHER_RULE}))
    ruled = CLI.invoke(app, ["machine", "allow", "Mac"])
    assert ruled.exit_code == 1 and "CREDENTIAL_POLICY_CHANGED_SINCE_SHOWN" in ruled.output
    assert _stored(store)["machines"] == {profile.machine_id: OTHER_RULE}


OTHER_VALUES: dict[str, Any] = {
    "machine_id": OTHER, "host": lan(77), "port": 2222, "username": "root", "auth_method": AuthMethod.SSH_AGENT,
    "key_auth_method": AuthMethod.SSH_AGENT, "auth_ref": "secretref://env/ANOTHER_KEY", "host_public_key": "another key",
    "identity_alert": "another alert"}


def test_the_cases_are_exactly_the_shown_fields() -> None:
    """A field that is taken out of the tuple must fail here, not take its own case away with it."""
    assert set(OTHER_VALUES) == set(access._SHOWN_FIELDS)


@pytest.mark.parametrize("field", sorted(OTHER_VALUES))
def test_every_shown_field_counts_when_the_machine_is_read_again(store: InventoryStore, probe: FakeProbe, typing: Callable[..., None],
                                                                 monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    profile = _key_machine(store, probe)
    changed = profile.model_copy(update={field: OTHER_VALUES[field]})
    assert getattr(changed, field) != getattr(profile, field)
    real = InventoryStore.load
    seen: list[str] = []

    def load(self: InventoryStore) -> Any:
        now = real(self)
        return now.model_copy(update={"machines": (changed,)}) if seen else now

    monkeypatch.setattr(InventoryStore, "load", load)
    typing(before=lambda: seen.append("shown"))
    result = CLI.invoke(app, ["machine", "allow", "Mac"])
    assert result.exit_code == 1 and "MACHINE_CHANGED_SINCE_SHOWN" in result.output and not _policy_path(store).exists()


def test_a_name_that_would_steer_the_terminal_is_shown_as_escapes(store: InventoryStore, probe: FakeProbe) -> None:
    """The inventory refuses such a name; the question to the person does not rely on that."""
    profile = _key_machine(store, probe).model_copy(update={"display_name": "Mac\u202e\x1b[2J\u200b"})
    text = access._described(profile, {"username": "operator"}, None)
    assert "Mac\\u202e\\u001b[2J\\u200b (mach-" in text and not any(ch in text for ch in "\u202e\x1b\u200b")


def test_a_deeply_nested_policy_is_invalid_and_not_a_crash(store: InventoryStore, probe: FakeProbe, typing: Callable[..., None]) -> None:
    _key_machine(store, probe)
    typing()
    path = _policy_path(store)
    path.write_text("[" * 30_000, encoding="utf-8")
    path.chmod(0o600)
    result = CLI.invoke(app, ["machine", "allow", "Mac"])
    assert result.exit_code == 1 and "REFUSED CREDENTIAL_POLICY_INVALID" in result.output, repr(result.exception)


@pytest.mark.parametrize(("name", "option"), [("policy.json", "{path}"), ("my policy.json", '"{path}"'), ("a$b.json", "PATH/TO/POLICY.json")])
def test_the_hints_keep_the_policy_file_that_was_named(store: InventoryStore, probe: FakeProbe, typing: Callable[..., None], name: str,
                                                      option: str) -> None:
    probe.place(lan(20), host_key("mac"))
    path = store.path.parent / name
    if option == "{path}" and "\\" in str(path):
        option = '"{path}"'  # a shell of Git for Windows would drop the backslashes
    named = f"--credential-policy {option.format(path=path)}"
    added = CLI.invoke(app, ["machine", "add", "--name", "Mac", "--host", lan(20), "--user", "operator", "--auth", "ssh-key",
                             "--auth-ref", KEY_REF, "--fingerprint", host_key("mac").fingerprint, "--credential-policy", str(path)])
    assert f"pados machine allow Mac {named}" in added.output, added.output
    typing()
    allowed = CLI.invoke(app, ["machine", "allow", "Mac", "--credential-policy", str(path)])
    assert f"pados machine test Mac {named}" in allowed.output and f"pados machine disallow Mac {named}" in allowed.output
    assert path.exists() and not _policy_path(store).exists()


def test_a_console_with_a_small_character_set_does_not_break_the_question(store: InventoryStore, probe: FakeProbe,
                                                                         typing: Callable[..., None]) -> None:
    _key_machine(store, probe)
    typing()
    path = store.path.parent / "\u00ef \U0001f41b.json"
    result = CliRunner(charset="cp950").invoke(app, ["machine", "allow", "Mac", "--credential-policy", str(path)])
    assert result.exit_code == 0 and path.exists(), repr(result.exception)


def test_a_policy_that_cannot_be_read_is_never_overwritten(store: InventoryStore, probe: FakeProbe,
                                                           typing: Callable[..., None]) -> None:
    _key_machine(store, probe)
    typing()
    path = _policy_path(store)
    path.write_text('{"machines": ', encoding="utf-8")
    path.chmod(0o600)
    for command in ("allow", "disallow"):
        result = CLI.invoke(app, ["machine", command, "Mac"])
        assert result.exit_code == 1 and "CREDENTIAL_POLICY_INVALID" in result.output
    assert path.read_text(encoding="utf-8") == '{"machines": '


def test_a_policy_that_another_command_holds_is_reported(store: InventoryStore, probe: FakeProbe, typing: Callable[..., None],
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    _key_machine(store, probe)
    typing()
    monkeypatch.setattr(access, "LOCK_SECONDS", 0.05)
    with store_lock(_policy_path(store)):
        busy = CLI.invoke(app, ["machine", "allow", "Mac"])
    assert busy.exit_code == 1 and "CREDENTIAL_POLICY_BUSY" in busy.output


def test_an_agent_key_is_pinned_from_its_public_key_file(store: InventoryStore, probe: FakeProbe, typing: Callable[..., None],
                                                         tmp_path: Path) -> None:
    profile = enroll(store, probe)
    typing()
    bare = CLI.invoke(app, ["machine", "allow", "Mac"])
    assert bare.exit_code == 1 and "PUBLIC_KEY_REQUIRED" in bare.output and "--public-key" in bare.output
    public = tmp_path / "id_ed25519.pub"
    public.write_text(user_public_key().replace("pados@home-base", "Some Person@a computer") + "\n", encoding="utf-8")
    result = CLI.invoke(app, ["machine", "allow", "Mac", "--public-key", str(public)])
    fingerprint = agent_key_fingerprint(user_public_key())
    assert result.exit_code == 0 and fingerprint in result.output
    rule = _stored(store)["machines"][profile.machine_id]
    assert rule["allowed_agent_key_fingerprints"] == [fingerprint] and "Person" not in json.dumps(rule)
    decision = CredentialPolicy.load(_policy_path(store)).decide(profile)
    assert decision.agent_public_keys == (" ".join(user_public_key().split()[:2]),)


def _noting(real: Callable[..., Any], opened: list[str]) -> Callable[..., Any]:
    def noted(path: Path, *arguments: Any, **options: Any) -> Any:
        opened.append(path.name)
        return real(path, *arguments, **options)

    return noted


@pytest.mark.parametrize(("name", "content"), [
    ("id_ed25519", "x"), ("wrong.pub", "-----BEGIN OPENSSH PRIVATE " + "KEY-----\nSENTINEL\n"), ("two.pub", "TWO"),
    ("large.pub", "a" * 40_000), ("absent.pub", None),
], ids=["private-name", "private-text", "two-keys", "too-large", "absent"])
def test_only_one_public_key_file_is_read(store: InventoryStore, probe: FakeProbe, typing: Callable[..., None], tmp_path: Path,
                                          name: str, content: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    enroll(store, probe)
    typing()
    if content is not None:
        content = f"{user_public_key('a')}\n{user_public_key('b')}\n" if content == "TWO" else content
        (tmp_path / name).write_text(content, encoding="utf-8")
    opened: list[str] = []
    monkeypatch.setattr(access.Path, "open", _noting(access.Path.open, opened))
    result = CLI.invoke(app, ["machine", "allow", "Mac", "--public-key", str(tmp_path / name)])
    assert name.endswith(".pub") or name not in opened  # a private key named by mistake is not even opened
    assert result.exit_code == 1 and "PUBLIC_KEY_" in result.output and "SENTINEL" not in result.output
    assert not _policy_path(store).exists()


def test_what_pados_cannot_use_or_must_not_trust_is_not_allowed(store: InventoryStore, probe: FakeProbe,
                                                                typing: Callable[..., None]) -> None:
    typing()
    unknown = CLI.invoke(app, ["machine", "allow", "nobody"])
    assert unknown.exit_code == 1 and "MACHINE_NOT_FOUND" in unknown.output
    enroll(store, probe, name="Vault", auth="os-credential", auth_ref="oscred://keychain/pados-mac")
    helper = CLI.invoke(app, ["machine", "allow", "Vault"])
    assert helper.exit_code == 1 and "OS_CREDENTIAL_REF_REQUIRES_HELPER" in helper.output
    enroll(store, probe, name="Box", host=lan(30), seed="box", auth="ssh-key", auth_ref=KEY_REF)
    probe.place(lan(30), host_key("impostor"))
    CLI.invoke(app, ["machine", "test", "Box"])
    alert = CLI.invoke(app, ["machine", "allow", "Box"])
    assert alert.exit_code == 1 and "MACHINE_HAS_IDENTITY_ALERT" in alert.output
    assert not _policy_path(store).exists()


def test_a_removed_machine_can_still_lose_its_permission(store: InventoryStore, probe: FakeProbe,
                                                         typing: Callable[..., None]) -> None:
    profile = _key_machine(store, probe)
    typing()
    CLI.invoke(app, ["machine", "allow", "Mac"])
    removed = CLI.invoke(app, ["machine", "remove", "Mac"])
    assert f"pados machine disallow {profile.machine_id}" in removed.output
    assert CLI.invoke(app, ["machine", "disallow", profile.machine_id]).exit_code == 0
    assert _stored(store)["machines"] == {}


def test_add_and_test_say_what_comes_next(store: InventoryStore, probe: FakeProbe, typing: Callable[..., None]) -> None:
    probe.place(lan(20), host_key("mac"))
    added = CLI.invoke(app, ["machine", "add", "--name", "My Mac", "--host", lan(20), "--user", "operator", "--auth", "ssh-key",
                             "--auth-ref", KEY_REF, "--fingerprint", host_key("mac").fingerprint])
    # A name with a space, or anything a shell would act on, is replaced by the id.
    assert added.exit_code == 0 and f"pados machine allow {host_key('mac').machine_id}" in added.output
    typing()
    assert CLI.invoke(app, ["machine", "allow", "My Mac"]).exit_code == 0
    assert "pados machine allow" not in CLI.invoke(app, ["machine", "test", "My Mac"]).output


@pytest.mark.parametrize(("code", "says"), [
    ("CREDENTIAL_POLICY_REQUIRED", "pados machine allow Mac"), ("CREDENTIAL_POLICY_NO_RULE", "pados machine allow Mac"),
    ("CREDENTIAL_POLICY_MACHINE_CHANGED", "pados machine allow Mac"), ("AUTH_REF_UNAVAILABLE", "PADOS_MAC_KEY"),
    ("MACHINE_AUTH_REQUIRED", "authorized_keys"), ("HOST_KEY_MISMATCH", "Do not sign in"),
    ("SSH_AGENT_UNAVAILABLE", "SSH_AUTH_SOCK"), ("MACHINE_UNREACHABLE", "did not answer"), ("SOMETHING_NEW", ""),
])
def test_each_result_of_a_test_names_its_next_step(store: InventoryStore, probe: FakeProbe, code: str, says: str) -> None:
    text = access.next_step(_key_machine(store, probe), code)
    assert says in text and (bool(text) is bool(says))


def test_only_the_terminal_command_reaches_the_policy() -> None:
    """No page, agent, tool or work kind imports the module, and it asks the person itself: no caller can skip that."""
    root = Path(pados.__file__).resolve().parent
    users = [path.relative_to(root).as_posix() for path in root.rglob("*.py")
             for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig")))
             if (isinstance(node, ast.ImportFrom) and node.module and (
                 node.module == "pados.machines.access" or (node.module == "pados.machines" and any(n.name == "access" for n in node.names))))
             or (isinstance(node, ast.Import) and any(name.name == "pados.machines.access" for name in node.names))]
    assert set(users) == {"cli/machine_access.py"}


@pytest.mark.skipif(sys.platform == "win32", reason="mode bits are POSIX")
def test_the_policy_is_readable_by_its_owner_only(store: InventoryStore, probe: FakeProbe, typing: Callable[..., None]) -> None:
    _key_machine(store, probe)
    typing()
    CLI.invoke(app, ["machine", "allow", "Mac"])
    assert _policy_path(store).stat().st_mode & 0o777 == 0o600
