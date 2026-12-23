# SPDX-License-Identifier: AGPL-3.0-only
"""SecretRef boundary for enterprise capabilities.

Credentials are referenced by ``secretref://<provider>/<path>`` only (the
existing PADOS grant syntax). Resolution happens only inside
``SecretBoundary.resolved`` for references the PADOS grant authorized; the
resolved value never appears in manifests, receipts, reports or logs.
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterator, Mapping
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from functools import cache
from typing import Protocol

from pados.execution.authorization import _valid_secret_ref

REDACTED = "[REDACTED]"
# Values that look like credentials must never be written where a SecretRef belongs.
_SECRET_LIKE = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|xox[abp]-[A-Za-z0-9-]{8,}|AKIA[0-9A-Z]{12,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?i:bearer)\s+[A-Za-z0-9._-]{12,})"
)


def is_secret_ref(value: object) -> bool:
    return isinstance(value, str) and _valid_secret_ref(value)


# PADOS's own configuration is never a credential to hand to a provider: an env reference naming one of PADOS's settings
# (the database password, the control token hash, ...) or the reserved prefixes would send it to the provider's host.
_RESERVED_ENV_PREFIXES = ("PADOS_DB_", "PADOS_CONTROL_", "PADOS_IDENTITY_")


@cache
def _pados_setting_names() -> frozenset[str]:
    from pados.config import Settings  # local import: pados.config must stay importable without this module

    return frozenset((field.alias or name).upper() for name, field in Settings.model_fields.items())


def reserved_env_name(name: str) -> bool:
    upper = name.upper()
    return upper in _pados_setting_names() or upper.startswith(_RESERVED_ENV_PREFIXES)


def reserved_env_ref(ref: str) -> bool:
    """True for ``secretref://env/<NAME>`` where NAME is reserved for PADOS's own configuration."""
    prefix = "secretref://env/"
    return ref.startswith(prefix) and reserved_env_name(ref[len(prefix):])


def looks_like_secret(value: str) -> bool:
    return _SECRET_LIKE.search(value) is not None


class SecretValue:
    """A resolved secret that refuses to render itself."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return f"SecretValue({REDACTED})"

    __str__ = __repr__


def _stored_value(name: str) -> str | None:
    from pados.install.credentials import stored_environment_value  # local import: only an installation has a store

    return None if reserved_env_name(name) else stored_environment_value(name)


class _ServiceEnvironment(Mapping[str, str]):
    """The environment, with the keys that the owner stored for this installation behind it. It lists only the
    environment, so that a copy of it never holds a stored key."""

    def __getitem__(self, name: str) -> str:
        value = os.environ.get(name) or _stored_value(name)
        if value is None:
            raise KeyError(name)
        return value

    def __iter__(self) -> Iterator[str]:
        return iter(os.environ)

    def __len__(self) -> int:
        return len(os.environ)


def service_environment() -> Mapping[str, str]:
    return _ServiceEnvironment()


def environment_secret_present(name: str) -> bool:
    """Whether a provider key can be resolved. The value itself stays here."""
    return bool(service_environment().get(name))


class SecretResolver(Protocol):
    def resolve(self, ref: str) -> SecretValue | None:
        """Resolve one reference; ``None`` when unavailable."""


class EnvironmentSecretResolver:
    """Resolves ``secretref://env/<NAME>`` from the environment, then from the installation's credential store
    (``pados secret set NAME``). An explicit mapping is used alone."""

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        self._environ = os.environ if environ is None else environ
        self._stored = environ is None

    def resolve(self, ref: str) -> SecretValue | None:
        if not ref.startswith("secretref://env/"):
            return None
        name = ref.removeprefix("secretref://env/")
        value = self._environ.get(name) or (_stored_value(name) if self._stored else None)
        return SecretValue(value) if value else None


class SecretBoundary:
    def __init__(self, resolver: SecretResolver) -> None:
        self._resolver = resolver

    @contextmanager
    def resolved(self, refs: AbstractSet[str], *, authorized_refs: AbstractSet[str]) -> Iterator[dict[str, SecretValue]]:
        """Resolve authorized references for the duration of one execution."""
        if any(not is_secret_ref(ref) for ref in refs):
            raise PermissionError("SECRET_REFERENCE_REQUIRED")
        if not refs <= authorized_refs:
            raise PermissionError("SECRET_REFERENCE_NOT_AUTHORIZED")
        values: dict[str, SecretValue] = {}
        for ref in sorted(refs):
            value = self._resolver.resolve(ref)
            if value is None:
                raise PermissionError("SECRET_REFERENCE_UNAVAILABLE")
            values[ref] = value
        try:
            yield values
        finally:
            values.clear()


def redact(text: str, secrets: Mapping[str, SecretValue] | None = None) -> str:
    """Remove resolved secret material and credential-shaped values from text."""
    for value in (secrets or {}).values():
        raw = value.reveal()
        if raw:
            text = text.replace(raw, REDACTED)
    return _SECRET_LIKE.sub(REDACTED, text)
