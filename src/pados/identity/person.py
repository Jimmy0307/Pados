# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a person is at this process's own terminal, and what they typed there.

For local commands that only a person may give (a factory plan, the authorization of a local model). It is not a PADOS
operator decision and cannot be used as one, so this module does not touch the operator issuing code.
"""
from __future__ import annotations

import sys

from pados.identity import windows_account

MAX_TYPED = 200


class NotConfirmed(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _at_terminal() -> bool:
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
        # On Windows isatty() is also true for NUL.
        return sys.platform != "win32" or (windows_account.is_console(sys.stdin) and windows_account.is_console(sys.stdout))
    except (AttributeError, OSError, ValueError):
        return False


def at_terminal() -> bool:
    return _at_terminal()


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


def answered(prompt: str) -> str:
    """One line that a person typed at this terminal, for a choice in a menu. It agrees to nothing: that is ``confirmed``."""
    if not _at_terminal():
        raise NotConfirmed("A_PERSON_AT_A_TERMINAL_IS_REQUIRED")
    try:
        return _typed(prompt).strip()
    except OSError:
        raise NotConfirmed("A_PERSON_AT_A_TERMINAL_IS_REQUIRED") from None


def confirmed(prompt: str, expected: str, *same: str) -> str:
    """The OS account of the person who typed ``expected`` at this terminal, or a word that the caller names as the same."""
    if not _at_terminal():
        raise NotConfirmed("A_PERSON_AT_A_TERMINAL_IS_REQUIRED")
    try:
        if _typed(prompt).strip() not in (expected, *same):
            raise NotConfirmed("CONFIRMATION_MISMATCH")
        return _account()
    except OSError:
        raise NotConfirmed("A_PERSON_AT_A_TERMINAL_IS_REQUIRED") from None
