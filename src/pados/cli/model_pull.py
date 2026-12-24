# SPDX-License-Identifier: AGPL-3.0-only
"""``pados model pull``: get a model from its publisher, after a person saw its size and licence."""
from __future__ import annotations

from typing import Annotated, Any

import typer

from pados.cli.model import _ERRORS, _refuse, _show, model_app
from pados.config import get_settings
from pados.identity.person import confirmed
from pados.model_downloads.https import DownloadRefused
from pados.model_downloads.offers import GGUF
from pados.model_downloads.service import DONE, ModelDownloads, Wanted

GIB = 1024**3
LICENCE_CHARS = 600


def _next(record: dict[str, Any]) -> list[str]:
    if record["kind"] == GGUF:
        return [f'pados runtime configure <provider id> --executable <llama-server> --model "{record["file"]}" --port 8080']
    return [f"pados model measure ollama-local {record['name']}"]


def _shown(offer: dict[str, Any]) -> dict[str, Any]:
    text = offer["licence_text"] or ""
    return {"download": offer["name"], "from": offer["source"], "size_gib": round(offer["size_bytes"] / GIB, 2),
            "licence": offer["licence"] or "NOT_STATED_BY_THE_PUBLISHER",
            **({"licence_begins": text[:LICENCE_CHARS]} if text else {}), "sha256": offer["digest"],
            "sha256_basis": offer["digest_basis"], "sees_pictures_with_its_own_file": offer["has_projector"],
            "disk": offer["disk"]}


@model_app.command("pull")
def model_pull(
    source: Annotated[str, typer.Argument(help="An Ollama model such as qwen3-vl:2b-instruct, or the https address of a GGUF file.")],
    sha256: Annotated[str | None, typer.Option("--sha256", help="Of the GGUF file. Not needed for Hugging Face, which states it.")] = None,
) -> None:
    """Download a model. Shows size and licence first. Ctrl+C stops it; the same command continues it.

    A downloaded model is not measured and not authorized: that stays a decision of its own."""
    desk = ModelDownloads(get_settings())
    wanted = Wanted(url=source, sha256=sha256) if "://" in source else Wanted(model=source, sha256=sha256)
    try:
        offer = desk.offer(wanted)
        _show(_shown(offer))
        if offer["disk"]["enough"] is False:
            raise DownloadRefused("NOT_ENOUGH_DISK_SPACE")
        word = offer["offer_id"][:6]
        account = confirmed(f"Type {word} to download it: ", word)

        def watch(done: int) -> None:
            typer.echo(f"\r{done / GIB:.2f} of {offer['size_bytes'] / GIB:.2f} GiB", err=True, nl=False)

        record = desk.run(wanted, offer["offer_id"], by=account, watch=watch)
        typer.echo("", err=True)
        if record["state"] != DONE:
            typer.echo("Not finished. What has arrived is kept; the same command continues.", err=True)
            raise DownloadRefused(record["code"] or "DOWNLOAD_CANCELLED")
        _show({"downloaded": record["name"], "compared_with_publisher": record["compared"], "file": record["file"],
               "admission": "NOT_MEASURED_AND_NOT_AUTHORIZED", "next": _next(record)})
    except (*_ERRORS, DownloadRefused) as exc:
        raise _refuse(exc) from None
