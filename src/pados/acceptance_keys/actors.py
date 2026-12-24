# SPDX-License-Identifier: AGPL-3.0-only
"""The remote actors with the keys of the shared registry, read again for every request.

Keys written into the remote configuration by hand keep working, except one that was revoked here. When the registry
cannot be trusted, no actor has a key: reading goes on, and every decision is refused.
"""
from __future__ import annotations

from dataclasses import replace

from pados.acceptance_keys.registry import KeyRegistry
from pados.identity.errors import IdentityError
from pados.remote.auth import RemoteActor, RemoteActorRegistry, RemoteSession


class ActorsWithKeys(RemoteActorRegistry):
    def __init__(self, configured: RemoteActorRegistry, keys: KeyRegistry, rp_id: str | None) -> None:
        super().__init__(configured.actors())
        self._keys, self._rp_id = keys, rp_id

    def _with_keys(self, actor: RemoteActor) -> RemoteActor:
        try:
            registered = [item.credential() for item in self._keys.active(actor.actor_id, self._rp_id or "")]
            revoked = self._keys.revoked_credentials()
        except IdentityError:
            return replace(actor, presence_credentials=())
        kept = [item for item in actor.presence_credentials if item.credential_id not in revoked]
        by_id = {item.credential_id: item for item in (*kept, *registered)}
        return replace(actor, presence_credentials=tuple(by_id.values()))

    def authenticate(self, actor_id: str | None, presented: str | None) -> RemoteSession:
        session = super().authenticate(actor_id, presented)
        return replace(session, actor=self._with_keys(session.actor))

    def get(self, actor_id: str) -> RemoteActor | None:
        actor = super().get(actor_id)
        return None if actor is None else self._with_keys(actor)

    def actors(self) -> tuple[RemoteActor, ...]:
        return tuple(self._with_keys(item) for item in super().actors())
