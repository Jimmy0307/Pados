# SPDX-License-Identifier: AGPL-3.0-only
"""F-18 and F-20: decisions, Markdown sources and run contexts are checked like every other thing PADOS keeps."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from pados.memory import repository
from pados.memory import service as memory_service
from pados.product_loop.authorization import ProductAuthorizationError, product_dispatch_hash
from tests.security.test_rc2_arch1_product_dispatch_authority import _request, _service

TOKEN = "ghp_" + "b" * 36
ESCAPE = "done \x1b[31mred\x1b[0m"


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    monkeypatch.setattr(repository, "insert_decision", lambda _s, **row: rows.append(row) or "d-1")
    monkeypatch.setattr(repository, "register_source", lambda _s, **row: rows.append(row) or "s-1")
    monkeypatch.setattr(memory_service, "add_memory_record", lambda _s, **row: rows.append(row) or "m-1")
    return rows


@pytest.mark.parametrize("value", [TOKEN, ESCAPE])
@pytest.mark.parametrize("field", ["question", "decision", "rationale"])
def test_a_decision_with_a_token_or_terminal_output_is_not_recorded(stored: list[dict[str, Any]], field: str,
                                                                    value: str) -> None:
    texts = {"question": "Which?", "decision": "This.", "rationale": "Because.", field: f"see {value}"}
    with pytest.raises(ValueError, match="rejected in " + field):
        memory_service.record_decision(None, project_id="p", run_id="r", decision_type="d",  # type: ignore[arg-type]
                                       status="ACCEPTED", **texts)
    assert stored == []


@pytest.mark.parametrize("value", [TOKEN, ESCAPE])
def test_a_markdown_source_with_a_token_or_terminal_output_is_not_registered(
        stored: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str) -> None:
    source = tmp_path / "notes.md"
    source.write_text(f"# Notes\n\n{value}\n", encoding="utf-8")
    monkeypatch.setattr(memory_service, "_assert_registered_path", lambda *_a, **_k: source)
    with pytest.raises(ValueError, match="markdown_source"):
        memory_service.register_markdown_source(None, project_id="p", path=source)  # type: ignore[arg-type]
    assert stored == []


@pytest.mark.parametrize("context", [{"password": "x"}, {"nested": {"scrollback": "..."}}, {"note": TOKEN},
                                     {"note": "x" * 30_000}])
def test_a_run_with_a_prohibited_context_is_refused_before_anything_is_kept(tmp_path: Path,
                                                                            context: dict[str, Any]) -> None:
    service, gateway, maker = _service(tmp_path)
    kept: list[dict[str, Any]] = []

    async def persist(payload: dict[str, Any]) -> None:
        kept.append(payload)

    gateway.persist_run_context = persist  # type: ignore[method-assign]
    request = _request(tmp_path).model_copy(update={"context": context})
    ref = gateway.grant_approval(request.scope_id, product_dispatch_hash(request))
    with pytest.raises(ProductAuthorizationError, match="CONTEXT_NOT_MINIMIZED") as refused:
        asyncio.run(service.execute(request.model_copy(update={"approval_ref": ref})))
    assert kept == [] and maker.calls == 0 and TOKEN not in str(refused.value)


def test_the_stored_copy_of_the_projects_own_context_holds_no_credential() -> None:
    from pados.product_loop.context_guard import without_credentials

    built = {"sources": [{"path": "README.md", "text": f"token {TOKEN}"}], "scope_version": 3, "extensions": None}
    kept = without_credentials(built)
    assert TOKEN not in json.dumps(kept)
    assert kept["scope_version"] == 3 and kept["sources"][0]["path"] == "README.md"
    assert TOKEN in built["sources"][0]["text"]  # the run itself keeps what it was given


@pytest.mark.parametrize("value", [TOKEN, "github_pat_" + "a" * 30, "xoxb-" + "1" * 20, "AKIA" + "A" * 16])
def test_a_project_document_name_or_task_text_with_a_provider_token_is_refused(value: str) -> None:
    """The same gap as F-18 in the other places a person's text is stored."""
    from pados.control.product_errors import ProductControlError
    from pados.control.project_documents import encode_content
    from pados.memory.security import holds_credential

    with pytest.raises(ProductControlError, match="DOCUMENT_CONTENT_REJECTED"):
        encode_content(f"# Notes\n\nuse {value}\n")
    assert holds_credential(value)
    assert encode_content("# Notes\n\nRotate the token every 90 days; see the password manager.\n")
