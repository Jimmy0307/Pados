# SPDX-License-Identifier: AGPL-3.0-only
"""What the work routes share: refusals as HTTP answers, and whether the local model may be used."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from fastapi import HTTPException
from sqlalchemy.exc import DataError, NoResultFound

from pados.control.product_errors import ProductControlError
from pados.project_knowledge.errors import KnowledgeError
from pados.runtime_plane import governed
from pados.work_kinds import registry
from pados.work_kinds.inputs import InputRefused
from pados.work_management.common import WorkRefused
from pados.worker import registry as worker_registry


def run(handler: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return {"status": "ok", **handler()}
    except WorkRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    except ProductControlError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except InputRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except KnowledgeError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except NoResultFound as exc:
        raise HTTPException(status_code=404, detail="NOT_FOUND") from exc
    except DataError as exc:
        raise HTTPException(status_code=422, detail="INVALID_IDENTIFIER") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def models_ready(settings: Any, project_id: str, wanted: Iterable[str | None]) -> frozenset[str] | None:
    """The kinds among ``wanted`` that an authorized local model can do now; None when none of them needs a model."""
    asked = registry.model_kinds() & {kind for kind in wanted if kind is not None}
    if not asked:
        return None
    if not model_ready(settings, project_id):
        return frozenset()
    seeing = registry.DESCRIBE not in asked or governed.model_that_sees(settings, project_id)
    return asked if seeing else asked - {registry.DESCRIBE}


def model_ready(settings: Any, project_id: str) -> bool:
    """Whether a measured local model is authorized to summarize for this project (the worker registry's answer)."""
    found = worker_registry.discover_workers(settings, project_id=project_id)
    return any(spec.worker_type.value == "OLLAMA" and spec.availability.value == "AVAILABLE"
               and any(item.value == "SUMMARIZE" for item in spec.capabilities) for spec in found.values())
