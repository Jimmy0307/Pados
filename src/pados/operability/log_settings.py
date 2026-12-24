# SPDX-License-Identifier: AGPL-3.0-only
"""Where the log settings lead: the directory, the limits, and what is in the directory now."""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path

from pados.config import Settings, artifact_root
from pados.install.home import installed_home
from pados.operability.logfiles import LogPolicy, Segment, SegmentWriter, captured_output, segments

# Files that earlier versions and the launchers wrote. They are listed and can be removed by a confirmed cleanup
# (lifecycle), never automatically.
LEGACY_PATTERNS = ("api-*.out.log", "api-*.err.log", "pados-serve.*.log", "pados-web.*.log", "web-*.std*.log",
                   "pados-api.linux.log", "pados-web.linux.log", "start.log", "start.error.log", "backup.log", "restore.log", "server-*.log")


@dataclass(frozen=True)
class LogStatus:
    policy: LogPolicy
    segments: tuple[Segment, ...]
    other_files: tuple[Path, ...]


def log_policy(settings: Settings) -> LogPolicy:
    """The configured directory, else the ``logs`` directory of the installation, else ``runtime/logs``."""
    home = installed_home()
    directory = (Path(settings.log_dir).expanduser() if settings.log_dir else
                 home / "logs" if home is not None else artifact_root(settings).parent / "logs")
    return LogPolicy(directory.resolve(), settings.log_max_bytes, settings.log_files)


def legacy_logs(directory: Path) -> tuple[Path, ...]:
    current = {item.path.name for item in segments(directory)}
    found = {path for pattern in LEGACY_PATTERNS for path in directory.glob(pattern)
             if path.name not in current and path.is_file() and not path.is_symlink()}
    return tuple(sorted(found))


def old_logs(settings: Settings) -> tuple[Path, ...]:
    """Logs of earlier versions. Those never wrote to ``PADOS_LOG_DIR``, where such names belong to other programs."""
    return () if settings.log_dir else legacy_logs(log_policy(settings).directory)


def log_status(settings: Settings) -> LogStatus:
    policy = log_policy(settings)
    return LogStatus(policy, tuple(segments(policy.directory)), old_logs(settings))


def server_log(component: str, settings: Settings) -> AbstractContextManager[SegmentWriter]:
    return captured_output(component, log_policy(settings))
