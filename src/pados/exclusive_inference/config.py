# SPDX-License-Identifier: AGPL-3.0-only
"""The operator's configuration: which model to start, how, and which programs may be paused for it."""
from __future__ import annotations

import json
import ntpath
import os
import re
from pathlib import Path, PureWindowsPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

CONFIG_SCHEMA = "pados.exclusive-inference.config.v1"
MAX_CONFIG_BYTES = 64 * 1024

# Never paused, whatever the configuration says: the operating system, security software, shells and terminals,
# databases, development and research programs, and AI coding agents that may hold unsaved work.
PROTECTED_PROGRAMS = frozenset(f"{name}.exe" for name in (
    "system registry smss csrss wininit winlogon services lsass lsaiso svchost dwm explorer fontdrvhost sihost "
    "taskhostw taskmgr ctfmon runtimebroker searchhost searchindexer startmenuexperiencehost shellexperiencehost "
    "conhost openconsole audiodg spoolsv wudfhost dllhost wmiprvse "
    "msmpeng nissrv mpdefendercoreservice securityhealthservice securityhealthsystray smartscreen "
    "cmd powershell pwsh windowsterminal bash wsl wslhost wslservice vmmem vmmemwsl vmcompute vmware-vmx "
    "postgres pg_ctl mysqld mongod sqlservr redis-server docker com.docker.backend com.docker.service dockerd "
    "python pythonw node git code cursor windsurf zed devenv idea64 pycharm64 rstudio matlab comsol jupyter "
    "claude codex pados ssh sshd ssh-agent nvcontainer nvdisplay.container"
).split()) | frozenset({"nvdisplay.container.exe", "memory compression", "memcompression", "code - insiders.exe"})
_PROTECTED_PREFIX = re.compile(r"^(python|pypy|node|postgres)[0-9.]*(\.exe)?$")


def protected_name(name: str) -> bool:
    lowered = name.lower()
    return lowered in PROTECTED_PROGRAMS or f"{lowered}.exe" in PROTECTED_PROGRAMS or bool(_PROTECTED_PREFIX.match(lowered))


class ExclusiveError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def program_key(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(path)) if os.name == "nt" else os.path.normpath(path)


class RuntimeConfig(_Model):
    """How ``llama-server`` is started. A closed set of options: there is no free-form flag."""

    executable: str
    model: str
    projector: str | None = None  # the file with which the model sees pictures
    port: int = Field(default=18080, ge=1024, le=65535)
    context_tokens: int = Field(default=8192, ge=512, le=262_144)
    gpu_layers: int | Literal["auto", "all"] = "auto"
    cpu_moe_layers: int | None = Field(default=None, ge=0, le=512)
    threads: int | None = Field(default=None, ge=1, le=256)
    load_mode: Literal["auto", "mmap", "none", "mlock"] = "auto"
    ready_timeout_seconds: int = Field(default=600, ge=5, le=3600)
    # The digest 'pados exclusive identity' printed. When set, every part is hashed before each start.
    expected_manifest_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")

    @field_validator("executable", "model", "projector")
    @classmethod
    def absolute(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not os.path.isabs(value) or value.startswith(("\\\\", "//")):
            raise ValueError("LOCAL_ABSOLUTE_PATH_REQUIRED")
        return value

    def command(self) -> list[str]:
        # Without an alias the server names the model by its full path, which would then appear in every record.
        argv = [self.executable, "--model", self.model, "--alias", PureWindowsPath(self.model).name, "--host", "127.0.0.1", "--port", str(self.port),
                "--ctx-size", str(self.context_tokens), "--parallel", "1", "--gpu-layers", str(self.gpu_layers)]
        if self.projector is not None:
            argv += ["--mmproj", self.projector]
        if self.cpu_moe_layers is not None:
            argv += ["--n-cpu-moe", str(self.cpu_moe_layers)]
        if self.threads is not None:
            argv += ["--threads", str(self.threads)]
        if self.load_mode != "auto":
            argv += ["--load-mode", self.load_mode]
        return argv


class ExclusiveConfig(_Model):
    schema_version: Literal["pados.exclusive-inference.config.v1"] = Field(alias="schema")
    runtime: RuntimeConfig
    suspend: tuple[str, ...] = Field(default=(), max_length=64)  # full executable paths the operator permits
    unload_ollama: bool = False  # ask a loopback Ollama to release loaded models; it reloads them on demand
    ollama_endpoint: str = "http://127.0.0.1:11434"
    min_available_ram_mib: int = Field(default=6144, ge=0, le=1_048_576)
    min_free_vram_mib: int = Field(default=0, ge=0, le=1_048_576)
    # Kept free on top of the part of the model that the GPU cannot hold.
    ram_margin_mib: int = Field(default=4096, ge=0, le=1_048_576)
    # Start although the model does not fit: a memory-mapped model is then read from the disk while it runs, which is
    # slow and squeezes every other program. The two minimums above still apply.
    accept_paging: bool = False

    @field_validator("suspend")
    @classmethod
    def permitted(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for item in value:
            if not (ntpath.isabs(item) if os.name == "nt" else os.path.isabs(item)):
                raise ValueError("SUSPEND_ENTRY_NOT_A_FULL_PATH")
            if protected_name(ntpath.basename(item)):
                raise ValueError("SUSPEND_ENTRY_PROTECTED")
        if len({program_key(item) for item in value}) != len(value):
            raise ValueError("SUSPEND_ENTRY_DUPLICATE")
        return value

    @field_validator("ollama_endpoint")
    @classmethod
    def loopback(cls, value: str) -> str:
        from pados.local_intelligence.runtimes import loopback_endpoint

        if loopback_endpoint(value) is None:
            raise ValueError("OLLAMA_ENDPOINT_NOT_LOOPBACK")
        return value


def load_config(path: Path) -> ExclusiveConfig:
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_CONFIG_BYTES:
            raise ExclusiveError("EXCLUSIVE_CONFIG_INVALID")
        document: Any = json.loads(raw.decode("utf-8-sig"))
        return ExclusiveConfig.model_validate(document)
    except OSError:
        raise ExclusiveError("EXCLUSIVE_CONFIG_UNAVAILABLE") from None
    except ValidationError as exc:
        text = str(exc)
        code = next((name for name in ("SUSPEND_ENTRY_PROTECTED", "SUSPEND_ENTRY_NOT_A_FULL_PATH",
                                       "SUSPEND_ENTRY_DUPLICATE", "OLLAMA_ENDPOINT_NOT_LOOPBACK",
                                       "LOCAL_ABSOLUTE_PATH_REQUIRED") if name in text), "EXCLUSIVE_CONFIG_INVALID")
        raise ExclusiveError(code) from None
    except ValueError:
        raise ExclusiveError("EXCLUSIVE_CONFIG_INVALID") from None
