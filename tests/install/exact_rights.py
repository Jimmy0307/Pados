# SPDX-License-Identifier: AGPL-3.0-only
"""A file or folder that has exactly the named rights. On some computers ``icacls /inheritance:r`` leaves entries of the administrators and
of the owner behind: a test of a closed folder then tried an open one, and nothing was refused."""
from __future__ import annotations

import subprocess
from pathlib import Path

from pados.identity import private_folders


def _only(path: Path, *grants: str) -> None:
    def icacls(*words: str) -> None:
        subprocess.run(["icacls", str(path), *words], check=True, capture_output=True)

    icacls("/inheritance:r")
    for account in ("*S-1-5-32-544", "*S-1-5-18", "*S-1-3-4", f"*{private_folders.fs_security.current_user_sid()}"):
        icacls("/remove:g", account)  # the owner may still give the rights below
    icacls("/grant:r", *grants)
    found = private_folders.access_list(path)
    assert found.count("(A;") == len(grants), f"these rights are not exact: {found}"


__all__ = ["_only"]
