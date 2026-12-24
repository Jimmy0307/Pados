"""Session guard: tests must never rewrite tracked authoritative or historical evidence."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Tracked evidence and history that no test may mutate. Source and test files
# are deliberately excluded so an in-progress edit never trips the guard.
GUARDED = ("runtime/artifacts", "outputs", "wiki", "RELEASE_MANIFEST.json", "config/release_manifest.json")


def tracked_evidence_digests(root: Path = ROOT) -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "-z", "--", *GUARDED], cwd=root, capture_output=True, check=False)
    if listed.returncode != 0:
        return {}
    # A gate runner that writes its own tracked logs while pytest runs declares
    # that directory explicitly; nothing else is excluded.
    excluded = tuple(p for p in os.environ.get("PADOS_TEST_EVIDENCE_GUARD_EXCLUDE", "").split(os.pathsep) if p)
    digests: dict[str, str] = {}
    for name in filter(None, listed.stdout.decode().split("\0")):
        if excluded and name.startswith(excluded):
            continue
        path = root / name
        digests[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "<missing>"
    return digests


@pytest.fixture(autouse=True)
def no_key_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads or writes the key store of the person who runs it. ``tests/enterprise/test_key_store.py`` opens it."""
    from pados.enterprise import key_store

    def _closed(*_scope: object) -> None:
        raise key_store.KeyStoreError("KEY_STORE_NOT_ON_THIS_SYSTEM")

    monkeypatch.setattr(key_store, "backend", _closed)


@pytest.fixture(scope="session")
def _checkout_of_the_tests(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("checkout")


@pytest.fixture(autouse=True)
def own_checkout(_checkout_of_the_tests: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing a test writes lands in the source it runs from, or in the PADOS that is installed for the person who runs it: a test, and
    each process it starts, has a ``PADOS_HOME`` of its own unless it names another."""
    from pados.install import home

    monkeypatch.setenv("PADOS_HOME", str(_checkout_of_the_tests / "installed"))
    monkeypatch.setattr(home, "checkout_root", lambda: _checkout_of_the_tests)


@pytest.fixture(scope="session", autouse=True)
def program_copies_of_the_tests(_checkout_of_the_tests: Path) -> Iterator[None]:
    """The readable program copies of contained workers (Windows) are made once for all tests, whatever settings a test makes."""
    from pados.execution import contained_program

    inside = Path("runtime", "local", "cache", "contained")
    before = set((ROOT / inside).glob("*"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(contained_program, "cache_folder", lambda: _checkout_of_the_tests / inside)
        yield
    assert set((ROOT / inside).glob("*")) <= before, "a process that a test started had no PADOS_HOME and copied programs into the checkout"


@pytest.fixture(scope="session", autouse=True)
def no_real_home(_checkout_of_the_tests: Path) -> Iterator[None]:
    """A test that would use the PADOS folder of the person who runs it fails, also when it took ``PADOS_HOME`` away."""
    from pados.install import home

    real = home.default_home(sys.platform, {**os.environ, "PADOS_HOME": ""}, str(Path.home()))
    asked = home.default_home

    def guarded(platform: str, environ: Mapping[str, str], user_home: str) -> str:
        found = asked(platform, environ, user_home)
        if environ is os.environ and found == real:
            pytest.fail(f"this test would use the real PADOS folder {found}; set PADOS_HOME to a folder of the test")
        return found

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(home, "default_home", guarded)
        patch.setenv("PADOS_HOME", str(_checkout_of_the_tests / "installed"))  # for what is made before the first test
        yield


@pytest.fixture(scope="session", autouse=True)
def tracked_evidence_is_not_mutated():
    before = tracked_evidence_digests()
    yield
    after = tracked_evidence_digests()
    changed = sorted(name for name in before if after.get(name) != before[name])
    assert not changed, f"tests mutated tracked evidence: {changed[:20]}"
