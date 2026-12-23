# SPDX-License-Identifier: AGPL-3.0-only
"""Stable node identity and credential-bound identity proofs.

The node id is derived from a random identity key persisted in the node's
state directory, so it survives restarts and is independent of hostname or
address. Possession of the SecretRef-backed node credential is proven with an
HMAC over a PADOS-chosen nonce; a hostname or reachable address is never
sufficient identity.

The credential itself never travels (F-04). Each use has its own key, derived with
HKDF-SHA256 (RFC 5869) under its own label: the sign-in token PADOS sends, the key of
the node's identity proof and the key of its execution records. Whoever reads a
sign-in token off the network, or receives one at a false address, can neither prove
to be the node nor sign a record. The token names its handshake version, and there is
no fallback to an older one: PADOS and its nodes are updated together.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

IDENTITY_FILE = "node_identity.json"
HANDSHAKE_VERSION = "v2"
_KEY_SALT = b"pados-node-credential-v2"
_SIGN_IN, _PROOF, _RECORD = b"sign-in", b"identity-proof", b"execution-record"


@dataclass(frozen=True)
class NodeIdentity:
    node_id: str
    created_at: str


def load_or_create_identity(state_dir: Path, *, now: str) -> NodeIdentity:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / IDENTITY_FILE
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        key = bytes.fromhex(str(data["identity_key"]))
        if len(key) != 32:
            raise ValueError("NODE_IDENTITY_KEY_INVALID")
        return NodeIdentity(_node_id(key), str(data["created_at"]))
    key = secrets.token_bytes(32)
    payload = json.dumps({"identity_key": key.hex(), "created_at": now})
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(payload)
    return NodeIdentity(_node_id(key), now)


def _node_id(key: bytes) -> str:
    return "lcn-" + hashlib.sha256(b"pados-lcn-identity\n" + key).hexdigest()[:20]


def _derived_key(credential: str, label: bytes) -> bytes:
    """HKDF-SHA256 (extract, then one expand block of 32 bytes)."""
    extracted = hmac.new(_KEY_SALT, credential.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(extracted, label + b"\x01", hashlib.sha256).digest()


def sign_in_token(credential: str) -> str:
    """What PADOS sends to a node, and all that a listener on the way could learn."""
    return f"{HANDSHAKE_VERSION}.{_derived_key(credential, _SIGN_IN).hex()}"


def identity_proof(credential: str, node_id: str, nonce: str) -> str:
    message = f"pados-node-identity\n{node_id}\n{nonce}".encode()
    return hmac.new(_derived_key(credential, _PROOF), message, hashlib.sha256).hexdigest()


def record_mac(credential: str, record: dict[str, Any]) -> str:
    body = json.dumps({k: v for k, v in record.items() if k != "record_mac"}, sort_keys=True, separators=(",", ":"))
    return hmac.new(_derived_key(credential, _RECORD), b"pados-node-record\n" + body.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def verify(expected: str, actual: object) -> bool:
    return isinstance(actual, str) and hmac.compare_digest(expected, actual)


def credential_fingerprint(credential: str) -> str:
    """Non-reversible reference for logs and receipts."""
    return "cred:" + hashlib.sha256(b"pados-node-credential\n" + credential.encode("utf-8")).hexdigest()[:16]
