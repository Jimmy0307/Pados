# SPDX-License-Identifier: AGPL-3.0-only
"""``pados storage records`` and ``pados storage delete-records``."""
from __future__ import annotations

import json
from typing import Annotated

import typer

from pados.config import get_settings
from pados.identity.person import NotConfirmed, confirmed
from pados.operations import record_cleanup

_MEANING = {
    "STORAGE_CLEANUP": "deleted by: pados storage cleanup",
    "NOT_WRITTEN_BY_PADOS": "no part of PADOS writes this in an installation",
    "NOT_SET_UP": "this part is not set up, so there are no records",
    "EVIDENCE_IS_KEPT": "evidence: no command deletes it",
}
_REFUSED = {
    "RECORDS_KIND_NOT_DELETABLE_HERE": "This command deletes only the kinds that `pados storage records` shows with a place.",
    "RECORDS_NOT_SET_UP": "This part is not set up here, so there are no records.",
    "RECORDS_NOTHING_EXPIRED": "Nothing is old enough to delete.",
    "RECORDS_FILE_NOT_RECOGNIZED": "The file at that place was not written by this part of PADOS. It was not changed. Check the "
                                   "configured path.",
    "RECORDS_AUDIT_NOT_WRITTEN": "PADOS could not record the deletion, so it deleted nothing.",
    "RECORDS_AUDIT_DAMAGED": "The record of earlier deletions is damaged, so nothing was deleted. Keep the file and look at it first.",
    "RECORDS_DELETED_WITHOUT_RESULT_ON_RECORD": "The records were deleted. Only the start of the deletion is on record.",
    "RECORDS_WORK_IS_RUNNING": "Work is running, and its result may use the same content. Nothing was deleted. Try again when it is finished. "
                               "A run that broke off counts for 24 hours.",
    "RECORDS_DATABASE_NOT_AVAILABLE": "The database that says which results were rejected did not answer, so nothing was deleted.",
    "RECORDS_CONFIGURATION_INVALID": "The configuration file of this part can not be read. Correct it first.",
}


def register_record_commands(app: typer.Typer, stores: record_cleanup.Stores) -> None:
    @app.command("records")
    def storage_records(json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
        """Operational records by kind: where they are and how many are old enough to delete. Deletes nothing."""
        found = record_cleanup.records_view(get_settings(), stores)
        if json_output:
            typer.echo(json.dumps({"records": found}, indent=2, ensure_ascii=False))
            return
        for row in found:
            typer.echo(f"{row['kind']}: " + (f"{row['expired']} expired in {row['place']}" if row["state"] == "HERE"
                                             else _MEANING.get(row["state"], row["state"])))
        if any(row["expired"] for row in found):
            typer.echo("To delete the expired records of one kind: pados storage delete-records KIND")

    @app.command("delete-records")
    def storage_delete_records(kind: Annotated[str, typer.Argument(help="A kind that `pados storage records` shows with a place.")]) -> None:
        """Show how many expired records go, ask you to type the kind, then delete them. Newer records stay."""
        try:
            store = record_cleanup.preview(get_settings(), kind, stores)
            typer.echo(f"{store.expired()} expired records of {kind} in {store.place}. Records inside the retention window stay.")
            confirmed(f"Type {kind} to delete them: ", kind)
            shown, removed = store.expired(), record_cleanup.delete(store)
            typer.echo(f"deleted {removed}. On record in {record_cleanup.deletions().path}")
            if removed < shown:
                typer.echo(f"{shown - removed} stayed: they changed or came into use after the count, or an earlier deletion needs a look.")
        except (record_cleanup.RecordsRefused, NotConfirmed) as error:
            typer.echo(f"REFUSED {error.code}", err=True)
            if error.code in _REFUSED:
                typer.echo(_REFUSED[error.code], err=True)
            raise typer.Exit(1) from None
