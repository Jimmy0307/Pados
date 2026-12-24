# SPDX-License-Identifier: AGPL-3.0-only
"""Model downloads for the models page, behind the single ``control_auth``.

SESSION SCOPES (``src/pados/identity/scopes.py``): a paired browser may see the downloads. Asking a publisher, starting
and cancelling need the control token, because they contact an address that the caller names and fill this computer's
disk. The page shows a paired browser the command for the terminal instead. The model behind search by meaning follows
the same rule: everybody may read what it is, only the control token installs it or cancels.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pados.config import Settings
from pados.model_downloads.embedding import EmbeddingInstall
from pados.model_downloads.https import DownloadRefused
from pados.model_downloads.service import ModelDownloads, Wanted

ROOT, BY_OWNER = "/control/model-downloads", "control-token"
EMBEDDING = "/control/embedding-model"


class DownloadWanted(BaseModel):
    """Either an Ollama model or an https address of a GGUF file."""

    model_config = ConfigDict(extra="forbid")

    model: str | None = Field(default=None, min_length=1, max_length=250)
    url: str | None = Field(default=None, min_length=9, max_length=2000)
    sha256: str | None = Field(default=None, max_length=80)

    def wanted(self) -> Wanted:
        return Wanted(self.model, self.url, self.sha256)


class DownloadStart(DownloadWanted):
    """``offer_id`` of what the person saw and confirmed; anything else at the publisher is refused."""

    offer_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class EmbeddingStart(BaseModel):
    """Nothing here names a file or an address: PADOS knows both. ``offer_id`` says what the person was shown."""

    model_config = ConfigDict(extra="forbid")

    offer_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    accept_licenses: Literal[True]


def register_download_routes(app: FastAPI, settings: Settings, *, control_auth: Any,
                             downloads: ModelDownloads | None = None, embedding: EmbeddingInstall | None = None) -> None:
    ControlAuth = Annotated[None, control_auth]
    desk, meaning = downloads or ModelDownloads(settings), embedding or EmbeddingInstall(settings)

    def run(handler: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return {"status": "ok", **handler()}
        except DownloadRefused as exc:
            raise HTTPException(status_code=exc.status, detail=exc.code) from exc

    @app.get(ROOT)
    def model_downloads(_: ControlAuth) -> object:
        return run(lambda: {"downloads": desk.list_shown()})

    @app.post(ROOT + "/offer")
    def model_download_offer(payload: DownloadWanted, _: ControlAuth) -> object:
        """Asks the publisher for size and licence. Downloads nothing."""
        return run(lambda: {"offer": desk.offer(payload.wanted())})

    @app.post(ROOT)
    def model_download_start(payload: DownloadStart, _: ControlAuth) -> object:
        return run(lambda: {"download": desk.start(payload.wanted(), payload.offer_id, by=BY_OWNER)})

    @app.post(ROOT + "/{download_id}/cancel")
    def model_download_cancel(download_id: str, _: ControlAuth) -> object:
        return run(lambda: {"download": desk.cancel(download_id)})

    @app.get(EMBEDDING)
    def embedding_model(_: ControlAuth) -> object:
        """What search by meaning needs, whether it is here, and the last installation from the page."""
        return run(lambda: {"embedding": meaning.view()})

    @app.post(EMBEDDING + "/install")
    def embedding_model_install(payload: EmbeddingStart, _: ControlAuth) -> object:
        return run(lambda: {"install": meaning.start(payload.offer_id)})

    @app.post(EMBEDDING + "/cancel")
    def embedding_model_cancel(_: ControlAuth) -> object:
        return run(lambda: {"install": meaning.cancel()})
