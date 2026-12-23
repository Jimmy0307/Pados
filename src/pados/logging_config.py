# SPDX-License-Identifier: AGPL-3.0-only
import logging
import sys
from typing import Any, Literal, TextIO, cast

import structlog

from pados.operability.redaction import redact_event, redact_text


class _CurrentStream:
    """A file-like proxy for whatever ``sys.stderr`` or ``sys.stdout`` is at each write, never one captured earlier.

    A server replaces both with its bounded log after the CLI has already configured logging."""

    def __init__(self, name: Literal["stdout", "stderr"]) -> None:
        self._name = name

    def write(self, text: str) -> int:
        return int(getattr(sys, self._name).write(text))

    def flush(self) -> None:
        getattr(sys, self._name).flush()


class RedactingFormatter(logging.Formatter):
    """For every record of the standard library, also those of other packages, tracebacks included."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


LOG_LEVELS = {"DEBUG": logging.DEBUG, "INFO": logging.INFO, "WARNING": logging.WARNING, "WARN": logging.WARNING,
              "ERROR": logging.ERROR, "CRITICAL": logging.CRITICAL}


def resolve_log_level(level: object) -> tuple[int, str | None]:
    """The numeric level for a ``PADOS_LOG_LEVEL`` value, and a stable problem text when it is not a known level.

    An unknown value never stops a command: ``pados init`` and ``pados doctor`` must still run to repair the
    configuration. Logging falls back to INFO and the problem is reported (on standard error, and by ``doctor``).
    """
    name = str(level if level is not None else "").strip().upper()
    if not name:  # unset or blank (``PADOS_LOG_LEVEL=`` in a .env template) means the default
        return logging.INFO, None
    if name in LOG_LEVELS:
        return LOG_LEVELS[name], None
    # The value itself is not echoed: a mis-pasted value could be something that must not reach a log.
    return logging.INFO, ("PADOS_LOG_LEVEL_INVALID: the value is not one of DEBUG, INFO, WARNING, ERROR, CRITICAL; "
                          "logging at INFO")


def configure_logging(level: str = "INFO", *, to_stderr: bool = False) -> str | None:
    """JSON log events, to standard output by default (as the server has always logged).

    The CLI passes ``to_stderr=True`` so that a command's ``--json`` output on standard output stays one JSON
    document. The stream is resolved at each write, so a replaced or closed stream is never held on to. Returns the
    problem text when ``level`` is not a known level (logging then runs at INFO), after writing it to standard error.
    """
    numeric, problem = resolve_log_level(level)
    if problem is not None:
        print(problem, file=sys.stderr)
    stream = cast(TextIO, _CurrentStream("stderr" if to_stderr else "stdout"))
    logging.basicConfig(format="%(message)s", stream=stream, level=numeric)
    for handler in logging.getLogger().handlers:
        if type(handler) is logging.StreamHandler and type(handler.formatter) is logging.Formatter:
            handler.setFormatter(RedactingFormatter("%(message)s"))
    for name in ("httpx", "httpcore"):  # they write whole request addresses, and a query may hold a code or a key
        logging.getLogger(name).setLevel(max(numeric, logging.WARNING))
    structlog.configure(
        logger_factory=structlog.PrintLoggerFactory(file=stream),
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,
            redact_event,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric),
        cache_logger_on_first_use=False,  # a logger used before this call must follow it too
    )
    return problem


def get_logger(name: str, **context: Any) -> structlog.stdlib.BoundLogger:
    """A logger that looks up the configuration at each event. ``bind`` here would fix the default configuration, without
    redaction, for every logger that a module creates when it is imported."""
    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(name, **context))
