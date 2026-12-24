# SPDX-License-Identifier: AGPL-3.0-only
"""What ``pados language-server`` needs of this pack. The command belongs to core, which asks the person and never names a pack."""
from __future__ import annotations

from pathlib import Path

from pados.packs.language_servers import install, proof
from pados.packs.language_servers.servers import SERVERS
from pados.work_kinds.language_servers import AllowedServer, KnownName, ServerCopy, ServerNotUsable


class Source:
    def known(self) -> tuple[KnownName, ...]:
        return tuple(KnownName(item.name, item.install, tuple(sorted(item.languages))) for item in SERVERS.values())

    def copy(self, name: str, folder: Path | None, copies: Path, projects: tuple[Path, ...]) -> ServerCopy:
        server = SERVERS.get(name)
        if server is None:
            raise ServerNotUsable("LANGUAGE_SERVER_UNKNOWN", name[:40])
        found = install.find(server, folder)
        install.outside_of(found, projects)
        place, digest = install.keep(found, copies)
        return ServerCopy(AllowedServer(name=name, label=server.label, version=found.version, sha256=digest), place, found.package, found.node)

    def prove(self, server: AllowedServer, place: Path, area: Path) -> None:
        proof.prove(server, place, area)

    def discard(self, copies: Path, name: str, keeping: Path | None = None) -> None:
        install.discard(copies, name, keeping)
