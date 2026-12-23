# SPDX-License-Identifier: AGPL-3.0-only
"""F-04: what PADOS sends to a node must not let the receiver act as that node."""
from __future__ import annotations

import hashlib
import hmac
from pathlib import Path
from typing import Any

import httpx

from pados.compute_node import identity
from pados.compute_node.registry import NodeClient, NodeClientError, NodeRegistration
from tests.compute_node.node_support import CREDENTIAL_VALUE, make_node

NODE_ID = "lcn-" + "a" * 20


def _registration() -> NodeRegistration:
    return NodeRegistration(node_id=NODE_ID, endpoint="http://127.0.0.1:9", auth_ref="secretref://env/NODE_KEY",
                            authorized=True, project_ids=("*",))


def _impostor(seen: list[str]) -> Any:
    """A false node that answers with proofs made from everything it was sent."""
    def answer(request: httpx.Request) -> httpx.Response:
        token = request.headers["authorization"].removeprefix("Bearer ")
        seen.append(token)
        return httpx.Response(200, json={"node_id": NODE_ID, "identity_proof": identity.identity_proof(
            token, NODE_ID, request.url.params["nonce"])})
    return lambda endpoint: httpx.Client(base_url=endpoint, transport=httpx.MockTransport(answer))


def test_a_false_node_cannot_prove_an_identity_with_what_it_was_sent() -> None:
    seen: list[str] = []
    client = NodeClient(_registration(), CREDENTIAL_VALUE, http=_impostor(seen))
    try:
        client.verified("/manifest")
    except NodeClientError as refused:
        assert refused.code == "NODE_IDENTITY_PROOF_INVALID"
    else:
        raise AssertionError("the false node was accepted")
    assert seen and CREDENTIAL_VALUE not in seen[0]
    record = {"job_id": "j", "status": "SUCCEEDED"}
    assert identity.record_mac(seen[0], record) != identity.record_mac(CREDENTIAL_VALUE, record)


def test_each_use_has_its_own_key_and_the_derivation_is_hkdf() -> None:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    labels = (identity._SIGN_IN, identity._PROOF, identity._RECORD)
    keys = [identity._derived_key(CREDENTIAL_VALUE, label) for label in labels]
    assert len(set(keys)) == 3
    for label, key in zip(labels, keys, strict=True):
        assert key == HKDF(hashes.SHA256(), 32, identity._KEY_SALT, label).derive(CREDENTIAL_VALUE.encode())


def test_a_node_refuses_the_raw_credential_and_a_proof_of_the_old_handshake(tmp_path: Path) -> None:
    node = make_node(tmp_path)
    for value in (CREDENTIAL_VALUE, identity.sign_in_token(CREDENTIAL_VALUE).removeprefix("v2.")):
        assert node.client.get("/health", headers={"authorization": f"Bearer {value}"}).status_code == 401
    old = hmac.new(CREDENTIAL_VALUE.encode(), f"pados-node-identity\n{NODE_ID}\nn".encode(), hashlib.sha256).hexdigest()
    assert identity.identity_proof(CREDENTIAL_VALUE, NODE_ID, "n") != old


def test_a_node_cannot_have_the_sign_in_token_written_down_as_an_error_code() -> None:
    client = NodeClient(_registration(), CREDENTIAL_VALUE)
    sent = identity.sign_in_token(CREDENTIAL_VALUE).partition(".")[2].upper()
    assert client._error_code(sent) == "NODE_ERROR"
    assert client._error_code("QUEUE_FULL") == "QUEUE_FULL"
