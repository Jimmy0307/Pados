# SPDX-License-Identifier: AGPL-3.0-only
"""The malware scanner the owner named in the remote configuration.

``"malware_scanner": "clamav:/usr/bin/clamdscan"`` runs exactly that program with the file's bytes on standard input
(ClamAV: exit 0 clean, 1 infected). A setting that cannot be honoured refuses the start, and a scan that does not
finish or reports an error refuses the upload: a file is never recorded as clean without a scan that said so.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from pados.remote.staging import Scanner, StagingError

SCAN_TIMEOUT_SECONDS = 120
_PROGRAMS = frozenset({"clamscan", "clamdscan"})


def build_scanner(setting: str | None) -> Scanner | None:
    if setting is None:
        return None
    kind, _, location = setting.partition(":")
    program = Path(location)
    if kind != "clamav" or not program.is_absolute() or program.stem.lower() not in _PROGRAMS:
        raise ValueError("REMOTE_CONFIG_MALWARE_SCANNER_UNSUPPORTED")
    if not program.is_file() or not os.access(program, os.X_OK):
        raise ValueError("REMOTE_CONFIG_MALWARE_SCANNER_NOT_FOUND")

    def scan(content: bytes) -> bool:
        try:
            code = subprocess.run([str(program), "--no-summary", "-"], input=content, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=SCAN_TIMEOUT_SECONDS, check=False).returncode
        except (OSError, subprocess.TimeoutExpired):
            raise StagingError("MALWARE_SCAN_UNAVAILABLE") from None
        if code not in (0, 1):
            raise StagingError("MALWARE_SCAN_UNAVAILABLE")
        return code == 0

    return scan
