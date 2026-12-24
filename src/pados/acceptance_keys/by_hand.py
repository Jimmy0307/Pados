# SPDX-License-Identifier: AGPL-3.0-only
"""Keys that stand in ``remote.json`` (``presence_credentials``): written there by hand or by an earlier PADOS.

They count for the Remote console until the key file has them as revoked (``actors.py``). A reset must therefore know them.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

from pados.acceptance_keys.registry import KeyRecord, KeyStatus
from pados.remote.config import RemoteConfig


def revoked_records(path: Path, now: datetime) -> tuple[KeyRecord, ...]:
    """Every key of the file as a record that revokes it. ``OSError``, ``ValueError`` or ``TypeError``: it cannot be read."""
    config = RemoteConfig.load(str(path))
    return tuple(KeyRecord(
        key_id=f"key_{hashlib.sha256(item.credential_id.encode()).hexdigest()[:16]}", actor_id=actor.actor_id,
        rp_id=config.presence_rp_id or "remote.json", credential_id=item.credential_id, algorithm=item.algorithm,
        public_key_cose=item.public_key_cose, label=(item.label.strip() or "Key of remote.json")[:64], status=KeyStatus.REVOKED,
        registered_from="remote.json", registered_at=now, revoked_at=now)
        for actor in config.registry.actors() for item in actor.presence_credentials)
