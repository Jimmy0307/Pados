# SPDX-License-Identifier: AGPL-3.0-only
"""Container profiles that an interrupted run left behind (``pados.execution.container_leftovers``), for the sandbox."""
from __future__ import annotations

from collections.abc import Callable

from pados.dev_factory.plan import FactoryError
from pados.execution import container_leftovers
from pados.execution.container_leftovers import MIN_AGE, OWN, held, in_use, registered

__all__ = ["MIN_AGE", "OWN", "clear", "held", "in_use", "registered"]


def clear(unregister: Callable[[str], None], *, min_age: float = MIN_AGE) -> tuple[str, ...]:
    """Removes what is left and names it. One that Windows does not give up stays for the next time."""
    return container_leftovers.clear(unregister, min_age=min_age, refusal=FactoryError)
