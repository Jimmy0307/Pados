# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a person is at this process's own terminal, and what they typed there.

A factory approval is a local go-ahead for one run. It is not a PADOS operator decision and cannot be used as one, so
this module does not touch the operator issuing code.
"""
from __future__ import annotations

import sys

from pados.dev_factory.plan import FactoryError
from pados.identity import windows_account

MAX_TYPED = 200


def _at_terminal() -> bool:
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
        # On Windows isatty() is also true for NUL.
        return sys.platform != "win32" or (windows_account.is_console(sys.stdin) and windows_account.is_console(sys.stdout))
    except (AttributeError, OSError, ValueError):
        return False


def _typed(prompt: str) -> str:
    if sys.platform == "win32":
        return windows_account.read_console_line(prompt, MAX_TYPED)
    with open("/dev/tty", "r+", encoding="utf-8") as terminal:
        terminal.write(prompt)
        terminal.flush()
        return terminal.readline(MAX_TYPED)


def _account() -> str:
    if sys.platform == "win32":
        return windows_account.token_account().login
    import os
    import pwd

    return pwd.getpwuid(os.getuid()).pw_name


def confirmed(prompt: str, expected: str) -> str:
    """The OS account of the person who typed ``expected`` at this terminal."""
    if not _at_terminal():
        raise FactoryError("A_PERSON_AT_A_TERMINAL_IS_REQUIRED")
    try:
        if _typed(prompt).strip() != expected:
            raise FactoryError("CONFIRMATION_MISMATCH")
        return _account()
    except OSError:
        raise FactoryError("A_PERSON_AT_A_TERMINAL_IS_REQUIRED") from None
