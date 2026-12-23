# SPDX-License-Identifier: AGPL-3.0-only
"""F-09: CI installs only files whose hash is committed, and the shipped wheels are scanned for known vulnerabilities."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
HASH = "--hash=sha256:" + "a" * 64


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hashed_lock", ROOT / "scripts/release/hashed_lock.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lock = _module()


def test_the_committed_locks_hold_a_hash_for_every_pin_and_match_their_sources() -> None:
    lock.check()
    assert lock.pins(lock.CI_LOCK, hashed=True)["cryptography"] == lock.pins(
        ROOT / "requirements.lock", hashed=False)["cryptography"]


@pytest.mark.parametrize(("text", "code"), [
    ("a==1\n", "LOCK_HASH_MISSING"),
    (f"a==1 \\\nb==2 \\\n    {HASH}\n", "LOCK_LINE_INVALID"),
    (f"a>=1 \\\n    {HASH}\n", "LOCK_LINE_INVALID"),
    (f"a==1 \\\n    {HASH[:-1]}\n", "LOCK_LINE_INVALID"),
    ("--index-url https://example.invalid/simple\n", "LOCK_LINE_INVALID"),
    (f"a==1 \\\n    {HASH}\nA==2 \\\n    {HASH}\n", "LOCK_PIN_DUPLICATE"),
])
def test_an_unhashed_or_loose_lock_is_refused(tmp_path: Path, text: str, code: str) -> None:
    path = tmp_path / "x.lock"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(lock.LockError, match=code):
        lock.pins(path, hashed=True)


def test_a_version_changed_in_one_place_only_is_noticed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "requirements.lock"
    source.write_text("a==2\n", encoding="utf-8")
    monkeypatch.setattr(lock, "CI_SOURCES", (source,))
    with pytest.raises(lock.LockError, match="HASHED_LOCK_STALE"):
        lock.check()


def test_the_runtime_wheel_locks_ship_the_audited_versions() -> None:
    wanted = lock.expected_ci_pins()
    for platform in ("linux-x64", "win32-x64"):
        text = (ROOT / f"packages/scripts/runtime-wheels-{platform}.txt").read_text(encoding="utf-8")
        for line in (row for row in text.splitlines() if row and not row.startswith("#")):
            pin, _, digest = line.partition(" ")
            name, _, version = pin.partition("==")
            assert wanted[name.replace("_", "-").replace(".", "-").lower()] == version
            assert digest.removeprefix("--hash=sha256:") in lock.CI_LOCK.read_text(encoding="utf-8"), name


def test_the_security_workflow_audits_every_lock_without_an_ignore() -> None:
    text = (ROOT / ".github/workflows/security.yml").read_text(encoding="utf-8")
    for name in ("packages/scripts/runtime-wheels-linux-x64.txt", "packages/scripts/runtime-wheels-win32-x64.txt",
                 "requirements-ci.lock", "scripts/release/audit-requirements.lock"):
        assert f"python -m pip_audit --strict --disable-pip --require-hashes -r {name}\n" in text
    assert "--ignore-vuln" not in text
