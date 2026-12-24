# SPDX-License-Identifier: AGPL-3.0-only
"""A key store in memory for tests: no test writes into the one of the person who runs it."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from pados.enterprise import key_store
from pados.enterprise.key_store import InstallationSecrets, KeyStoreError, StoredKey


class MemoryKeys:
    kind = "MEMORY"

    def __init__(self) -> None:
        self.kept: dict[str, tuple[bytes, str]] = {}

    def save(self, name: str, value: bytes, address: str) -> None:
        self.kept[name] = (value, address)

    def read(self, name: str, address: str) -> bytes | None:
        value, bound = self.kept.get(name, (None, address))
        if bound != address:
            raise KeyStoreError("PROVIDER_KEY_FOR_ANOTHER_ADDRESS")
        return value

    def delete(self, name: str) -> bool:
        return self.kept.pop(name, None) is not None

    def entries(self) -> tuple[StoredKey, ...]:
        return tuple(StoredKey(name, "", address) for name, (_, address) in self.kept.items())

    def clear(self) -> int:
        count = len(self.kept)
        self.kept.clear()
        return count


def in_memory(home: Path) -> InstallationSecrets:
    return InstallationSecrets(home, MemoryKeys())


def use_memory(monkeypatch: pytest.MonkeyPatch) -> dict[str, MemoryKeys]:
    """Every installation of this test gets its own; returned by scope."""
    stores: dict[str, MemoryKeys] = {}

    def backend(scope: str, _index: Callable[[], Path]) -> MemoryKeys:
        return stores.setdefault(scope, MemoryKeys())

    monkeypatch.setattr(key_store, "backend", backend)
    return stores
