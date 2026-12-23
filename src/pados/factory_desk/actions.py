# SPDX-License-Identifier: AGPL-3.0-only
"""Start, stop and discard a factory run from the page.

Each writes one wish (``dev_factory.control``) and nothing else. Starting is for a run that a person approved at a
terminal; the process that then works checks that approval again. Stopping and discarding only take something away.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pados.dev_factory import control
from pados.dev_factory.journal import Journal
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.project_level import UNREADABLE, Project, allowed, projects_in
from pados.factory_desk.run_detail import _directory, blocked_code, run_detail
from pados.factory_desk.supervisor import FactorySupervisor
from pados.work_management.common import WorkRefused


class RunDesk:
    def __init__(self, root: Callable[[], Path | None], supervisor: FactorySupervisor,
                 sessions: Callable[[], AbstractContextManager[Session]], settings: Any) -> None:
        self._root, self._supervisor, self._sessions, self._settings = root, supervisor, sessions, settings

    def _projects(self) -> tuple[Project, ...]:
        try:
            with self._sessions() as session:
                return projects_in(session)
        except SQLAlchemyError:
            raise FactoryError(UNREADABLE) from None

    def page(self, run_id: str) -> dict[str, Any]:
        return {"run": run_detail(self._root(), run_id, drive=self._supervisor.about(run_id)),
                "supervisor": self._supervisor.state()}

    def start(self, run_id: str) -> dict[str, Any]:
        directory = _directory(self._root(), run_id)
        if self._supervisor.state() not in ("WORKING", "TROUBLE"):
            raise WorkRefused("FACTORY_SUPERVISOR_OFF")
        try:
            journal = Journal(directory)
            plan = journal.plan()
            state = journal.state()
            if (blocked := blocked_code(plan, state)) is not None:
                raise WorkRefused(blocked)
            allowed(plan, state.get("projects", {}), self._projects(), self._settings)  # the run asks again before every dispatch
            if control.refuse_discarded(directory).wanted != control.RUN:  # pressed twice, wished once
                control.want(directory, control.RUN)
                journal.event("START_REQUESTED")
        except FactoryError as exc:
            raise WorkRefused(exc.code) from None
        return self.page(run_id)

    def stop(self, run_id: str) -> dict[str, Any]:
        return self._wish(run_id, control.STOP, "STOP_REQUESTED")

    def discard(self, run_id: str) -> dict[str, Any]:
        """Final. The branch and the records stay on the disk; no command takes the run up again."""
        return self._wish(run_id, control.DISCARDED, "RUN_DISCARDED")

    def _wish(self, run_id: str, wanted: str, event: str) -> dict[str, Any]:
        directory = _directory(self._root(), run_id)
        try:
            if control.read(directory).wanted != wanted:
                control.want(directory, wanted)
                Journal(directory).event(event)
        except FactoryError as exc:
            raise WorkRefused(exc.code) from None
        return self.page(run_id)
