# SPDX-License-Identifier: AGPL-3.0-only
"""Which external runtimes the owner turned on (``runtimes.json``). Missing means: not configured."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from pados.connectivity.egress import endpoint_is_loopback
from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError, OwnerFile, Record, closed_code
from pados.mcp_gateway.model import (
    PinnedFile,
    check_command,
    check_environment_name,
    check_url,
    digest_of,
    pinned_files,
    project_uuids,
)

RuntimeName = Literal["rea", "openmaic"]
NAMES: tuple[RuntimeName, ...] = ("rea", "openmaic")


class _Runtime(Record):
    enabled: bool = True
    expected_version: str | None = Field(default=None, pattern=r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,39}$")
    project_ids: tuple[str, ...] = Field(min_length=1, max_length=32)
    max_classification: DataClassification = DataClassification.PUBLIC
    configured_at: datetime

    @field_validator("project_ids")
    @classmethod
    def _projects(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return project_uuids(value)

    @field_validator("max_classification")
    @classmethod
    def _level(cls, value: DataClassification) -> DataClassification:
        if value is DataClassification.RESTRICTED:
            raise ValueError("RUNTIME_RESTRICTED_NEVER_RELEASED")
        return value


class ReaRuntime(_Runtime):
    command: tuple[str, ...] = Field(min_length=1, max_length=40)
    env_names: tuple[str, ...] = Field(default=(), max_length=16)
    files: tuple[PinnedFile, ...] = ()

    @model_validator(mode="after")
    def _program(self) -> ReaRuntime:
        check_command(self.command)
        for name in self.env_names:
            check_environment_name(name)
        return self


class OpenMaicRuntime(_Runtime):
    endpoint: str = Field(max_length=200)

    @field_validator("endpoint")
    @classmethod
    def _local(cls, value: str) -> str:
        check_url(value)
        if not endpoint_is_loopback(value):
            raise ValueError("RUNTIME_ENDPOINT_NEEDS_LOOPBACK")
        return value.rstrip("/")


class Runtimes(Record):
    schema_version: Literal["pados.external-runtimes.v1"] = "pados.external-runtimes.v1"
    rea: ReaRuntime | None = None
    openmaic: OpenMaicRuntime | None = None


class RuntimeStore:
    def __init__(self, directory: Path) -> None:
        self._file = OwnerFile(Path(directory) / "runtimes.json", Runtimes, invalid="RUNTIME_SETTINGS_INVALID")

    def load(self) -> Runtimes:
        return self._file.load()

    def set_rea(self, runtime: ReaRuntime) -> ReaRuntime:
        pinned = runtime.model_copy(update={"files": pinned_files(runtime.command)})
        if runtime.command[0] not in {item.path for item in pinned.files}:
            raise ExtensionError("RUNTIME_PROGRAM_UNREADABLE")
        self._file.change(lambda current: current.model_copy(update={"rea": pinned}))
        return pinned

    def set_openmaic(self, runtime: OpenMaicRuntime) -> None:
        self._file.change(lambda current: current.model_copy(update={"openmaic": runtime}))

    def switch(self, name: RuntimeName, enabled: bool) -> None:
        def edit(current: Runtimes) -> Runtimes:
            found = getattr(current, name)
            if found is None:
                raise ExtensionError("RUNTIME_NOT_CONFIGURED")
            return current.model_copy(update={name: found.model_copy(update={"enabled": enabled})})

        self._file.change(edit)

    def remove(self, name: RuntimeName) -> None:
        self._file.change(lambda current: current.model_copy(update={name: None}))


def configured(build: type[ReaRuntime] | type[OpenMaicRuntime], **values: object) -> ReaRuntime | OpenMaicRuntime:
    try:
        return build.model_validate(values)
    except ValidationError as exc:
        raise ExtensionError(closed_code(exc, "RUNTIME_SETTINGS_INVALID")) from None


def rea_ready(runtime: ReaRuntime | None) -> ReaRuntime:
    if runtime is None:
        raise ExtensionError("RUNTIME_NOT_CONFIGURED")
    if not runtime.enabled:
        raise ExtensionError("RUNTIME_DISABLED")
    if any(digest_of(item.path) != item.sha256 for item in runtime.files):
        raise ExtensionError("RUNTIME_PROGRAM_CHANGED")
    return runtime


def openmaic_ready(runtime: OpenMaicRuntime | None) -> OpenMaicRuntime:
    if runtime is None:
        raise ExtensionError("RUNTIME_NOT_CONFIGURED")
    if not runtime.enabled:
        raise ExtensionError("RUNTIME_DISABLED")
    return runtime
