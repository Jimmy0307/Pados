# SPDX-License-Identifier: AGPL-3.0-only
"""The shapes of the External integrations page. Nothing here reads a file, a secret or the network."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class State(StrEnum):
    """What the configuration says. It never says that the service was reached."""

    CONFIGURED = "CONFIGURED"
    NOT_CONFIGURED = "NOT_CONFIGURED"
    INVALID = "INVALID"


class Label(StrEnum):
    """What this version of PADOS was tested against. There is no label for a live result: only the owner has one."""

    ADAPTER_READY = "ADAPTER_READY"  # code, contract and negative tests; the service itself was replaced by a function
    SIMULATED_PASS = "SIMULATED_PASS"  # the whole flow passed against a stand-in for the service
    NOT_LIVE_VALIDATED = "NOT_LIVE_VALIDATED"  # the real service was never used


@dataclass(frozen=True)
class Missing:
    """One thing that is not there yet. ``name`` is a setting, a variable or a field; never a value."""

    code: str
    name: str = ""


@dataclass(frozen=True)
class Entry:
    """One configured thing (a provider, a scanner use). ``code`` and ``reason`` explain ``INVALID``."""

    entry_id: str
    state: State
    code: str | None = None
    reason: str | None = None
    missing: tuple[Missing, ...] = ()
    facts: Mapping[str, str | int | bool] = field(default_factory=dict)


@dataclass(frozen=True)
class InputField:
    """A value the person may fill in on the page. It stays in the browser. No field is ever for a secret."""

    name: str
    example: str
    pattern: str
    value: str = ""


@dataclass(frozen=True)
class Template:
    """A file or setting to copy. ``<name>`` is replaced by the input field of that name, other marks stay."""

    template_id: str
    format: str  # "json" or "env"
    text: str


@dataclass(frozen=True)
class Integration:
    """What is known before any configuration is read."""

    integration_id: str
    label: Label
    evidence: tuple[str, ...]  # repository paths, ``file::test`` for one test
    runbook: str
    acceptance: str
    templates: tuple[Template, ...]
    fields: tuple[InputField, ...] = ()
    edited_on: str | None = None  # the page that edits it, when a browser may


def overall(entries: tuple[Entry, ...]) -> State:
    """One refused configuration is shown first, because it stops something the owner meant to use."""
    states = {entry.state for entry in entries}
    return next((state for state in (State.INVALID, State.CONFIGURED) if state in states), State.NOT_CONFIGURED)


def checked(entry_id: str, missing: tuple[Missing, ...], facts: Mapping[str, str | int | bool]) -> Entry:
    """``CONFIGURED`` only when nothing is missing."""
    return Entry(entry_id, State.NOT_CONFIGURED if missing else State.CONFIGURED, missing=missing, facts=facts)
