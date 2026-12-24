# SPDX-License-Identifier: AGPL-3.0-only
"""The places that name the model of the search by meaning show the one that is really used, and whether it is installed."""
from __future__ import annotations

import json
from typing import Any

import pytest
from typer.testing import CliRunner

from pados.cli.main import app
from pados.config import Settings
from pados.project_knowledge import indexing
from pados.project_knowledge.indexing import EMBEDDING_PIN
from pados.providers import discovery


class _Embedder:
    reason: str | None = None

    def unavailable(self) -> str | None:
        return self.reason


@pytest.mark.parametrize("reason", [None, "SEMANTIC_MODEL_NOT_INSTALLED"])
def test_the_entry_names_the_model_in_use_and_no_variable_changes_it(reason: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(indexing, "LocalEmbedder", type("Given", (_Embedder,), {"reason": reason}))
    monkeypatch.setenv("PADOS_EMBED_PROVIDER", "somebody-else")  # the name of the removed setting
    monkeypatch.setenv("PADOS_EMBED_MODEL", "another-model")
    (slot,) = [item for item in discovery.ai_runtime_catalog(Settings(), discover=False)["slots"] if item["id"] == "embedding"]
    assert (slot["provider"], slot["model"]) == ("local", EMBEDDING_PIN)
    assert slot["enabled"] is slot["configured"] is slot["available"] is (reason is None)
    assert slot["last_validation_result"] == (reason or "AVAILABLE")
    listed: dict[str, Any] = json.loads(CliRunner().invoke(app, ["abilities", "--json"]).output)
    assert listed["embedding"] == {"model": EMBEDDING_PIN, "installed": reason is None, "reason": reason}


def test_what_the_entry_names_is_what_an_index_is_built_with() -> None:
    assert indexing.LocalEmbedder().model == indexing.installed_embedding()["model"]
