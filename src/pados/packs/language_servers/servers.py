# SPDX-License-Identifier: AGPL-3.0-only
"""The language servers PADOS knows. A closed list with fixed arguments: no project, model or request adds to it.

Only servers that work inside the sandbox are here. ``docs/packs/language_servers/LANGUAGE_SERVERS.md`` says why clangd, gopls,
rust-analyzer and typescript-language-server are not.
"""
from __future__ import annotations

import json
import platform
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

PACKAGE, GUARD = "package", "guard.cjs"
NODE = "node.exe" if sys.platform == "win32" else "node"
# Neither Pyright nor PADOS wants the server to start programs: Pyright would ask a Python for its folders, and inside a Windows
# container that call never comes back. The sandbox is the boundary; this only makes the server go on without.
GUARD_SOURCE = """"use strict";
const processes = require("node:child_process");
for (const name of ["spawn", "spawnSync", "exec", "execSync", "execFile", "execFileSync", "fork"]) {
  processes[name] = () => { throw Object.assign(new Error("PADOS starts no programs"), { code: "ENOENT" }); };
}
"""
_PYTHON_RULES: Mapping[str, Any] = {"typeCheckingMode": "standard", "diagnosticMode": "openFilesOnly", "autoSearchPaths": True}
_NOT_FOUND_PYTHON = frozenset({"reportMissingImports", "reportMissingModuleSource"})
_NOT_FOUND_TYPESCRIPT = frozenset({"2307", "2580", "2582", "2591", "2593", "2688", "2792", "2875", "2882", "7016"})
_TYPESCRIPT_SETTINGS = {"compilerOptions": {
    "allowJs": True, "checkJs": False, "strict": True, "noEmit": True, "skipLibCheck": True, "target": "esnext", "module": "esnext",
    "moduleResolution": "bundler", "allowImportingTsExtensions": True, "jsx": "preserve", "types": []}, "include": ["**/*"]}


@dataclass(frozen=True)
class KnownServer:
    """``package`` is the npm package; ``launchers`` are the commands it brings, by which the package is found."""

    name: str
    label: str
    package: str
    launchers: tuple[str, ...]
    minimum: tuple[int, int, int]
    languages: Mapping[str, str]  # file name ending to the protocol's name of the language
    arguments: tuple[str, ...]
    native: bool = False  # a program of its own instead of JavaScript for Node.js
    settings: Mapping[str, Any] = field(default_factory=dict)  # by section, when the server asks
    own_files: Mapping[str, bytes] = field(default_factory=dict)  # settings of PADOS beside the copied files
    not_found: frozenset[str] = frozenset()  # codes of problems that come from packages PADOS does not copy

    @property
    def install(self) -> str:
        return f"npm install -g {self.package}"

    def command(self, folder: Path) -> list[str]:
        if self.native:
            return [str(folder / PACKAGE / "lib" / _executable()), *self.arguments]
        # Node.js would look at every folder above the program, which a Windows container may not.
        return [str(folder / NODE), "--preserve-symlinks", "--preserve-symlinks-main", "--max-old-space-size=3072",
                "--require", str(folder / GUARD), str(folder / PACKAGE / self.arguments[0]), *self.arguments[1:]]


def _executable() -> str:
    return "tsc.exe" if sys.platform == "win32" else "tsc"


def platform_package() -> str:
    """The part of ``typescript`` that holds the program for this computer."""
    machine = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower(), "unknown")
    return f"typescript-{'win32' if sys.platform == 'win32' else 'linux'}-{machine}"


_PYTHON_FILES = MappingProxyType({".py": "python", ".pyi": "python"})
_SCRIPT_FILES = MappingProxyType({
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "typescriptreact",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascriptreact"})

SERVERS: Mapping[str, KnownServer] = MappingProxyType({server.name: server for server in (
    KnownServer("pyright", "Pyright", "pyright", ("pyright-langserver", "pyright"), (1, 1, 390), _PYTHON_FILES,
                ("langserver.index.js", "--stdio"), not_found=_NOT_FOUND_PYTHON,
                settings={"python": {"analysis": _PYTHON_RULES}, "python.analysis": _PYTHON_RULES, "pyright": {"disableTaggedHints": True}}),
    KnownServer("basedpyright", "basedpyright", "basedpyright", ("basedpyright-langserver", "basedpyright"), (1, 28, 0), _PYTHON_FILES,
                ("langserver.index.js", "--stdio"), not_found=_NOT_FOUND_PYTHON,
                settings={"basedpyright": {"analysis": _PYTHON_RULES, "disableTaggedHints": True}, "basedpyright.analysis": _PYTHON_RULES,
                          "python": {}}),
    KnownServer("typescript", "TypeScript", "typescript", ("tsc",), (7, 0, 0), _SCRIPT_FILES, ("--lsp", "--stdio"), native=True,
                not_found=_NOT_FOUND_TYPESCRIPT, own_files={"tsconfig.json": json.dumps(_TYPESCRIPT_SETTINGS).encode()}),
)})
