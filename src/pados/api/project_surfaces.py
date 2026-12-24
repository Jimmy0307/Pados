# SPDX-License-Identifier: AGPL-3.0-only
"""The routes of the project pages, registered in one place. All use the same ``control_auth`` as every ``/control`` route."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from pados.compute_node.routes import register_device_routes
from pados.config import Settings
from pados.factory_desk.routes import register_factory_routes
from pados.memory_desk.routes import register_memory_routes
from pados.research_campaigns.routes import register_research_routes
from pados.schedules.routes import register_schedule_routes
from pados.vault.routes import register_vault_routes
from pados.work_management.planning_routes import register_planning_routes
from pados.work_management.routes import register_work_routes


def register_project_surfaces(app: FastAPI, settings: Settings, *, control_auth: Any, session_scope: Any,
                              knowledge: Any) -> None:
    # Goals, tasks, plans, monitor, decisions, recovery and settings.
    register_work_routes(app, settings, control_auth=control_auth, session_scope=session_scope, knowledge=knowledge)
    # Today, board, timeline, links, search, project changes and files.
    register_planning_routes(app, settings, control_auth=control_auth, session_scope=session_scope, knowledge=knowledge)
    register_device_routes(app, settings, control_auth=control_auth)  # the other computers and what may run there
    # Work that a person wants asked again at a time or for a new document version, and research campaigns.
    register_schedule_routes(app, settings, control_auth=control_auth, session_scope=session_scope, knowledge=knowledge)
    register_research_routes(app, settings, control_auth=control_auth, session_scope=session_scope, knowledge=knowledge)
    # The development factory: plan drafts and runs. Approving and deciding stay at a terminal.
    register_factory_routes(app, settings, control_auth=control_auth, session_scope=session_scope)
    register_memory_routes(app, settings, control_auth=control_auth, session_scope=session_scope, knowledge=knowledge)
    register_vault_routes(app, settings, control_auth=control_auth, session_scope=session_scope, knowledge=knowledge)
