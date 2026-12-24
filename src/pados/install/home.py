# SPDX-License-Identifier: AGPL-3.0-only
"""PADOS_HOME resolution and layout (mirrors ``packages/cli/lib/home.js``; shared vectors keep them equal).

Defaults follow each platform's per-user application-data convention:

* Windows: ``%LOCALAPPDATA%\\PADOS`` (per-user, not roaming: runtimes and databases must not roam);
* Linux: ``$XDG_DATA_HOME/pados`` (absolute values only), else ``~/.local/share/pados``;
* macOS: ``~/Library/Application Support/PADOS``.

``PADOS_HOME`` overrides the default and must be absolute. The drive-root ``pados`` directory of the system
drive is reserved (a developer checkout location) and is always refused.
"""
from __future__ import annotations

import ntpath
import os
import posixpath
import sys
from collections.abc import Mapping
from pathlib import Path

LAYOUT = ("config", "runtime", "data", "logs", "cache", "state")
EPHEMERAL_DIRECTORIES = ("cache",)
CONFIG_FILE = "pados.env"
STORAGE_PROFILE_FILE = "storage-profile.json"
CONTROL_TOKEN_FILE = "control.token"


COMPUTE_NODES, MACHINES, CONNECTIVITY = "compute-nodes.json", "machines.json", "connectivity.json"
_OPTIONAL = {"PADOS_COMPUTE_NODES_CONFIG": COMPUTE_NODES, "PADOS_MACHINES_CONFIG": MACHINES, "PADOS_CONNECTIVITY_CONFIG": CONNECTIVITY,
             "PADOS_REMOTE_CONFIG": "remote/remote.json"}


class HomeError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def default_home(platform: str, environ: Mapping[str, str], user_home: str) -> str:
    """Resolve PADOS_HOME for ``platform`` (``sys.platform`` style) without touching the filesystem."""
    paths = ntpath if platform == "win32" else posixpath
    override = environ.get("PADOS_HOME", "").strip()
    if override:
        if not paths.isabs(override):
            raise HomeError("PADOS_HOME_NOT_ABSOLUTE")
        candidate = paths.normpath(override)
    elif platform == "win32":
        local = environ.get("LOCALAPPDATA", "").strip()
        base = local if local and ntpath.isabs(local) else ntpath.join(user_home, "AppData", "Local")
        candidate = ntpath.normpath(ntpath.join(base, "PADOS"))
    elif platform == "darwin":
        candidate = posixpath.join(user_home, "Library", "Application Support", "PADOS")
    else:
        xdg = environ.get("XDG_DATA_HOME", "").strip()
        base = xdg if xdg and posixpath.isabs(xdg) else posixpath.join(user_home, ".local", "share")
        candidate = posixpath.normpath(posixpath.join(base, "pados"))
    if platform == "win32" and candidate.rstrip("\\").casefold() == "c:\\pados":
        raise HomeError("PADOS_HOME_RESERVED_PATH")
    return str(candidate)


def resolve_home(environ: Mapping[str, str] | None = None) -> Path:
    active = os.environ if environ is None else environ
    return Path(default_home(sys.platform, active, str(Path.home())))


def config_file(home: Path) -> Path:
    return home / "config" / CONFIG_FILE


def storage_profile_file(home: Path) -> Path:
    return home / "config" / STORAGE_PROFILE_FILE


def owner_paths(home: Path) -> dict[str, str]:
    """Where an installation keeps what the owner makes, for each setting that names no place itself.

    Core's own defaults are relative and meant for a checkout. In an installation they would lie inside the program
    directory of one version: gone after an update, and deleted by ``pados uninstall``.
    """
    local, data = home / "data" / "local", home / "data"
    paths = {"PADOS_ARTIFACT_ROOT": data / "artifacts", "PADOS_CORPUS_RUNTIME_ARTIFACT_ROOT": data / "corpus",
             "PADOS_PROVIDERS_SETUP": local / "providers.json", "PADOS_SETTINGS_FILE": local / "settings.json",
             "PADOS_IDENTITY_STORE_DIR": local / "identity", "PADOS_EXTENSIONS_DIR": local / "extensions",
             "PADOS_MODEL_CATALOG": local / "model-catalog.json", "PADOS_PROJECT_CHECKS": local / "project-checks.json",
             "PADOS_LANGUAGE_SERVERS": local / "language-servers.json"}
    # A configured file must exist, so each of these counts from the moment its command wrote it: ``pados model authorize``
    # or ``pados node add``, ``pados machine add``, ``pados connectivity configure``, and ``pados remote init``, without
    # which the console stays off.
    for setting, name in _OPTIONAL.items():
        if (local / name).is_file():
            paths[setting] = local / name
    return {key: str(path) for key, path in paths.items()}


def installed_home(environ: Mapping[str, str] | None = None) -> Path | None:
    """The installation this process belongs to; None when PADOS runs from its source, even if one is installed as well."""
    active = os.environ if environ is None else environ
    return resolve_home(active) if active.get("PADOS_CONFIG_FILE", "").strip() else None


def trial_home(environ: Mapping[str, str] | None = None) -> Path | None:
    """The folder that somebody named with ``PADOS_HOME`` alone and that is no installation: a trial of a checkout, which must
    not leave its copies of programs in the checkout. None when it is an installation: a checkout stays out of that."""
    active = os.environ if environ is None else environ
    if not active.get("PADOS_HOME", "").strip():
        return None
    home = resolve_home(active)
    return None if config_file(home).is_file() else home


def checkout_root() -> Path:
    """The folder of the source this process runs from; the current folder when the package is not in a checkout."""
    root = Path(__file__).resolve().parents[3]
    return root if (root / "pyproject.toml").is_file() else Path.cwd()


def _checkout_folder() -> Path:
    """Where a checkout keeps its own files. It does not depend on the folder a command is started in, so that the next command finds
    what an earlier one left."""
    from pados.config import get_settings  # local import: the settings are not needed in an installation

    return checkout_root() / Path(get_settings().providers_setup_path).parent


def optional_file(name: str) -> Path:
    """Where a command keeps an optional file when no setting names a place. An installation finds it at its next start. A checkout
    uses its own folder: it never writes into the data of an installed PADOS."""
    home = installed_home()
    return home / "data" / "local" / name if home is not None else _checkout_folder() / name


def own_folder(name: str, environ: Mapping[str, str] | None = None) -> Path:
    """A working folder of PADOS, such as the runs of the development factory: in the folder of the installation, or of the checkout."""
    home = installed_home(environ)
    return home / name if home is not None else _checkout_folder() / name


def ensure_layout(home: Path) -> None:
    for name in LAYOUT:
        (home / name).mkdir(parents=True, exist_ok=True)
