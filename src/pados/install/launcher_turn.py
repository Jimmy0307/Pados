# SPDX-License-Identifier: AGPL-3.0-only
"""One command gives one answer: this program or the start program, never both (packages/installer/launcher/launcher.c).

At its time limit the start program ends this one and says so. Without a turn it could do that in the moment after this program had
given its answer and before it had ended: then two answers stood in the output, and the second one was wrong.
"""
from __future__ import annotations

import functools
import os
import sys

EVENT = "PADOS_LAUNCHER_EVENT"
_SYNCHRONIZE, _GOT_IT = 0x00100000, 0


@functools.cache
def take() -> bool:
    """``False``: the start program was first and ends this one now. Without a start program, or with an older one, always ``True``."""
    name = os.environ.get(EVENT)
    if sys.platform != "win32" or not name:
        return True
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenEventW.restype = ctypes.c_void_p
    turn = kernel32.OpenEventW(_SYNCHRONIZE, False, name + "-answer")
    if not turn:
        return True
    try:
        return bool(kernel32.WaitForSingleObject(ctypes.c_void_p(turn), 0) == _GOT_IT)
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(turn))
