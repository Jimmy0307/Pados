# SPDX-License-Identifier: AGPL-3.0-only
"""The way out of a damaged reservation book: set aside, and only while nothing can use a model."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pados.cli import model as command
from pados.compute_node.line_stream import CancelToken
from pados.runtime_plane import book_repair
from pados.runtime_plane.book_repair import is_pados, other_pados_processes, set_aside
from pados.runtime_plane.reservations import Demand, ReservationBook, ReservationRefused


def _damaged(tmp_path: Path) -> ReservationBook:
    (tmp_path / "reservations.json").write_text("{", encoding="utf-8")
    return ReservationBook(tmp_path / "reservations.json")


def test_a_damaged_book_is_set_aside_and_work_goes_on(tmp_path: Path) -> None:
    book = _damaged(tmp_path)
    kept = set_aside(book, running=lambda: (), session=lambda: False)
    assert kept.read_text(encoding="utf-8") == "{" and kept.parent == tmp_path
    with book.reserve(Demand("a", "m", "CHAT", hold_seconds=5), CancelToken()):
        assert len(book.snapshot()) == 1


@pytest.mark.parametrize(("running", "session", "code"), [
    ((4711,), False, "PADOS_STILL_RUNNING"), ((), True, "EXCLUSIVE_SESSION_ACTIVE")])
def test_it_stays_while_something_may_use_a_model(tmp_path: Path, running: tuple[int, ...], session: bool, code: str) -> None:
    book = _damaged(tmp_path)
    with pytest.raises(ReservationRefused, match=f"^{code}$"):
        set_aside(book, running=lambda: running, session=lambda: session)
    assert book.path.read_text(encoding="utf-8") == "{"


def test_a_book_that_can_be_read_is_never_touched(tmp_path: Path) -> None:
    book = ReservationBook(tmp_path / "reservations.json")
    with book.reserve(Demand("a", "m", "CHAT", hold_seconds=5), CancelToken()):
        before = book.path.read_bytes()
        with pytest.raises(ReservationRefused, match="^RESERVATION_STORE_READABLE$"):
            set_aside(book, running=lambda: (), session=lambda: False)
        assert book.path.read_bytes() == before


def test_what_counts_as_pados() -> None:
    assert is_pados(["python", "-m", "pados", "serve"]) and is_pados(["python", "-m", "pados.worker.main"])
    assert is_pados([r"C:\x\Scripts\pados.exe", "serve"]) and is_pados(["uvicorn", "pados.api.app:create_app"])
    assert not is_pados(["postgres", "-D", "/home/x/pados/data"]) and not is_pados(["code", "/src/pados/readme.md"])


def test_a_running_process_of_pados_is_seen_and_this_command_is_not() -> None:
    before = other_pados_processes()
    child = subprocess.Popen([sys.executable, "-c", "import sys; print(1, flush=True); sys.stdin.read()", "pados.worker"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert child.stdout is not None and child.stdout.readline()
        assert child.pid in other_pados_processes() and child.pid not in before
    finally:
        child.communicate(b"")


def test_the_command_says_what_to_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book = _damaged(tmp_path)
    monkeypatch.setattr(command, "reset", lambda _: set_aside(book, running=lambda: (1,), session=lambda: False))
    refused = CliRunner().invoke(command.model_app, ["reset-work-list"])
    assert refused.exit_code == 1 and "pados down" in refused.output and "REFUSED PADOS_STILL_RUNNING" in refused.output
    monkeypatch.setattr(command, "reset", lambda _: set_aside(book, running=lambda: (), session=lambda: False))
    done = CliRunner().invoke(command.model_app, ["reset-work-list"])
    assert done.exit_code == 0 and "unreadable-" in done.output
    english, chinese = book_repair.MEANINGS["RESERVATION_STORE_UNREADABLE"]
    assert book_repair.COMMAND in english and book_repair.COMMAND in chinese
