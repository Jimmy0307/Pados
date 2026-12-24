# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a database error means that the database can not be reached now, so that asking again may help."""
from __future__ import annotations

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

DATABASE_UNAVAILABLE = "DATABASE_UNAVAILABLE"
# The server ends, starts, or has no connection left. A lost or refused connection has no code of the server at all.
_COMES_BACK = frozenset({"57P01", "57P02", "57P03", "53300"})
_CONNECTION_CLASS = "08"


def database_is_away(exc: BaseException) -> bool:
    """False for an error of a server that did answer a question: a limit of time, a lock, a full disk. While connecting, the
    driver gives no code, so a refused password or a missing database counts as away, too; the caller's limit ends that."""
    if not isinstance(exc, DBAPIError):
        return False
    if exc.connection_invalidated:
        return True
    if not isinstance(exc, (OperationalError, InterfaceError)):
        return False
    state = getattr(exc.orig, "sqlstate", None)
    return state is None or state in _COMES_BACK or str(state).startswith(_CONNECTION_CLASS)
