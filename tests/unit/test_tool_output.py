# SPDX-License-Identifier: AGPL-3.0-only
"""The output of a registered command survives whatever encoding the tool writes."""
from __future__ import annotations

import locale
import sys
from pathlib import Path

import pytest

from pados.operability.stop_signal import watching
from pados.worker import command
from pados.worker.schemas import CommandInvocation
from pados.worker.tool_output import as_text

WORDS = "找不到檔案 – ok"


@pytest.fixture
def cp950(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(locale, "getpreferredencoding", lambda _do=True: "cp950")


def test_utf8_and_the_code_page_are_both_read(cp950: None) -> None:
    assert as_text(WORDS.encode("utf-8")) == WORDS
    assert as_text("找不到檔案".encode("cp950")) == "找不到檔案"


def test_a_byte_that_fits_nothing_costs_one_mark_and_not_the_output(cp950: None) -> None:
    text = as_text(b"first\r\n\xff\xfe last\r\n")
    assert text.startswith("first\n") and text.endswith(" last\n") and "\ufffd" in text


def test_nothing_and_text_stay_as_they_are() -> None:
    assert as_text(None) == "" and as_text("a\r\nb") == "a\nb"


@pytest.mark.parametrize("watched", [False, True])
def test_a_command_keeps_its_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, watched: bool) -> None:
    code = f"import sys; sys.stdout.buffer.write({WORDS.encode('utf-8')!r}); sys.stderr.buffer.write(b'\\xff end')"
    monkeypatch.setattr(command, "build_argv", lambda *_args, **_kwargs: [sys.executable, "-I", "-c", code])
    invocation = CommandInvocation(command_id="python_version", working_directory=tmp_path, timeout_seconds=30)
    if watched:
        with watching(lambda: None):
            result = command.run_registered_command(invocation, project_root=tmp_path)
    else:
        result = command.run_registered_command(invocation, project_root=tmp_path)
    assert result["status"] == "SUCCEEDED" and result["stdout"] == WORDS
    assert str(result["stderr"]).endswith(" end")
