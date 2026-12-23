from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mcp_server_support import MINE, OTHER

from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError
from pados.identity.fs_security import problem
from pados.mcp_server.clients import ClientStore


def refused(call: object, *args: object, **kwargs: object) -> str:
    with pytest.raises(ExtensionError) as caught:
        call(*args, **kwargs)  # type: ignore[operator]
    return caught.value.code


def test_a_token_is_returned_once_and_stored_as_a_digest(tmp_path: Path) -> None:
    store = ClientStore(tmp_path / "x")
    client, token = store.add("claude-code", (MINE,))
    text = (tmp_path / "x" / "mcp-clients.json").read_text(encoding="utf-8")
    assert token not in text and token.rsplit("_", 1)[-1] not in text and client.token_sha256 in text
    assert store.authenticate(token) == client
    assert client.max_classification is DataClassification.PUBLIC and "drafts:write" not in client.scopes
    assert problem(tmp_path / "x") is None and problem(tmp_path / "x" / "mcp-clients.json") is None


def test_wrong_revoked_and_expired_tokens(tmp_path: Path) -> None:
    store, now = ClientStore(tmp_path), datetime.now(UTC)
    client, token = store.add("one", (MINE,), days=1, now=now)
    assert refused(store.authenticate, "") == "MCP_CLIENT_NOT_AUTHORISED"
    assert refused(store.authenticate, client.token_sha256) == "MCP_CLIENT_NOT_AUTHORISED"
    assert refused(store.authenticate, token[:-1] + ("A" if token[-1] != "A" else "B")) == "MCP_CLIENT_NOT_AUTHORISED"
    assert refused(store.authenticate, token, now=now + timedelta(days=1)) == "MCP_CLIENT_EXPIRED"
    store.revoke("one")
    assert refused(store.authenticate, token) == "MCP_CLIENT_REVOKED"


def test_a_new_token_for_a_name_ends_the_old_one(tmp_path: Path) -> None:
    store = ClientStore(tmp_path)
    _, old = store.add("one", (MINE,))
    assert refused(store.add, "one", (MINE,)) == "MCP_CLIENT_NAME_IN_USE"
    store.revoke("one")
    _, new = store.add("one", (OTHER,))
    assert store.authenticate(new).project_ids == (OTHER,)
    assert refused(store.authenticate, old) == "MCP_CLIENT_NOT_AUTHORISED"


@pytest.mark.parametrize(("change", "code"), [
    ({"name": "Bad Name"}, "MCP_CLIENT_NAME_INVALID"), ({"project_ids": ()}, "MCP_CLIENT_PROJECT_INVALID"),
    ({"project_ids": ("*",)}, "MCP_CLIENT_PROJECT_INVALID"), ({"days": 0}, "MCP_CLIENT_DAYS_INVALID"),
    ({"days": 4000}, "MCP_CLIENT_DAYS_INVALID"), ({"scopes": ()}, "MCP_CLIENT_SCOPE_INVALID"),
    ({"max_classification": DataClassification.RESTRICTED}, "MCP_RESTRICTED_NEVER_RELEASED"),
])
def test_refused_clients(tmp_path: Path, change: dict[str, object], code: str) -> None:
    values = {"name": "one", "project_ids": (MINE,), **change}
    assert refused(ClientStore(tmp_path).add, **values) == code


def test_a_damaged_file_lets_nobody_in(tmp_path: Path) -> None:
    store = ClientStore(tmp_path)
    _, token = store.add("one", (MINE,))
    (tmp_path / "mcp-clients.json").write_text("{", encoding="utf-8")
    assert refused(store.authenticate, token) == "MCP_CLIENTS_INVALID"
