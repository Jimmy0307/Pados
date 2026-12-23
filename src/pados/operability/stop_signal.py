# SPDX-License-Identifier: AGPL-3.0-only
"""A way to end work that is already running: a registered command or a local model call.

The caller that owns the work binds a check for the time it runs (``watching``). The work asks ``stop_reason()`` now
and then and raises ``StepStopped`` when somebody wants it to end. This carries no authority and changes no state: who
may cancel is decided by the route that cancels, and the records are changed by the governed cancel itself.

Without a bound check ``stop_reason()`` is always None and nothing behaves differently.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

RUN_CANCELLED = "RUN_CANCELLED"
SERVER_STOPPING = "SERVER_STOPPING"
POLL_SECONDS = 0.25

StopCheck = Callable[[], str | None]
_CHECK: ContextVar[StopCheck | None] = ContextVar("pados_stop_check", default=None)


class StepStopped(ValueError):
    """The work ended early because of ``code``. Nothing it produced may be recorded as a result."""

    def __init__(self, code: str) -> None:
        super().__init__(f"{code}: the running step was stopped before it finished")
        self.code = code


@contextmanager
def watching(check: StopCheck) -> Iterator[None]:
    before = _CHECK.set(check)
    try:
        yield
    finally:
        _CHECK.reset(before)


def is_watched() -> bool:
    return _CHECK.get() is not None


def stop_reason() -> str | None:
    """Why the running work must end now, or None."""
    check = _CHECK.get()
    return None if check is None else check()


def raise_if_stopped() -> None:
    reason = stop_reason()
    if reason is not None:
        raise StepStopped(reason)
