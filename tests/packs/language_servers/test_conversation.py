# SPDX-License-Identifier: AGPL-3.0-only
"""The conversation with a scripted server that misbehaves. Here it runs beside the test, because the server is ours; the tests of
the sandbox are in ``test_in_the_sandbox.py``."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from pados.packs.language_servers import inside
from pados.packs.language_servers.answer import Answer

FAKE = Path(__file__).with_name("fake_server.py")
FILES = {"a.py": "# 你好 😀\nx = '😀'; target = 1\n", "b.py": "from a import target\n", "p.py": "import p\n"}


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    made = tmp_path / "project"
    made.mkdir()
    for name, text in FILES.items():
        (made / name).write_text(text, encoding="utf-8", newline="\n")
    return made


def talk(folder: Path, how: str, *, seconds: float = 20, problems: bool = False) -> dict[str, Any]:
    question = {"problems": {"files": sorted(FILES)}} if problems else {
        "places": {"file": "a.py", "line": 1, "before": "x = '😀'; ", "open": ["b.py"]}}
    out = inside.converse({"server": [sys.executable, "-I", str(FAKE), how], "settings": {"known": {"yes": 1}}, "options": {},
                           "seconds": seconds, "languages": {".py": "python"}, **question}, folder)
    Answer.model_validate_json(json.dumps(out))  # what is written can always be read outside
    return out


@pytest.mark.parametrize("how", ["good", "split", "joined", "out-of-order", "flood", "utf-8", "utf-32"])
def test_definition_and_uses(folder: Path, how: str) -> None:
    out = talk(folder, how)
    assert (out["state"], out["failed"], out["unsettled"], out["unusable"]) == ("DONE", [], [], 0)
    assert len(out["definition"]) == 1 and len(out["references"]) == 2
    assert out["encoding"] == (how if how.startswith("utf") else "utf-16")
    assert out["definition"][0][1:3] == [1, len({"utf-8": "x = '😀'; ".encode(), "utf-32": "x = '😀'; "}.get(how, "x = '😀'; ".encode("utf-16-le")[::2]))]


@pytest.mark.parametrize(("how", "detail"), [
    ("wrong-length", "MESSAGE_NOT_JSON"), ("no-length", "HEADER_INVALID"), ("huge", "MESSAGE_TOO_LARGE"), ("no-json", "MESSAGE_NOT_JSON"),
    ("endless-header", "HEADER_INVALID"), ("deep", "MESSAGE_"), ("not-an-object", "MESSAGE_INVALID"), ("no-encoding", "POSITION_ENCODING_UNKNOWN")])
def test_what_is_no_protocol_ends_the_conversation(folder: Path, how: str, detail: str) -> None:
    started = time.monotonic()
    out = talk(folder, how)
    assert out["state"] == "PROTOCOL" and out["detail"].startswith(detail) and time.monotonic() - started < 15


@pytest.mark.parametrize("how", ["never", "chatter"])
def test_a_server_that_gives_no_answer_ends_with_the_time(folder: Path, how: str) -> None:
    started = time.monotonic()
    out = talk(folder, how, seconds=2)
    assert out["state"] == "TIMEOUT" and time.monotonic() - started < 10


def test_a_server_that_dies_or_can_not_do_it_says_so(folder: Path) -> None:
    out = talk(folder, "dies")
    assert (out["state"], out["detail"]) == ("DIED", "ENDED_BY_ITSELF") and "boom" in out["errors"]
    assert (talk(folder, "not-able")["state"], talk(folder, "not-able", problems=True)["detail"]) == ("NOT_SUPPORTED", "diagnosticProvider")


def test_a_server_that_was_refused_another_thread_is_told_apart(folder: Path) -> None:
    out = talk(folder, "no-more-programs")
    assert (out["state"], out["detail"]) == ("DIED", "TOO_MANY_PROGRAMS")


def test_an_answer_counts_only_when_it_comes_twice(folder: Path) -> None:
    out = talk(folder, "growing")  # the first answers know only a part of the uses
    assert len(out["references"]) == 2 and out["unsettled"] == []
    assert "definition" in talk(folder, "always-changing")["unsettled"]


def test_work_that_never_ends_is_not_called_finished(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settle = inside.Server.settle
    monkeypatch.setattr(inside.Server, "settle", lambda self, seconds=60.0: settle(self, min(seconds, 0.6)))
    assert talk(folder, "forever-busy")["unsettled"] == ["definition", "references"]


def test_no_answer_and_nothing_found_are_two_things(folder: Path) -> None:
    nothing, error = talk(folder, "nothing"), talk(folder, "error")
    assert (nothing["definition"], nothing["failed"], nothing["unsettled"]) == ([], [], [])
    assert (error["definition"], error["failed"]) == ([], ["definition", "references"])
    assert len(talk(folder, "cancels")["references"]) == 2


def test_the_server_can_not_make_pados_do_anything(folder: Path) -> None:
    out = talk(folder, "requests")
    said = json.loads(out["definition"][0][0].removeprefix("bundled:///"))
    assert [("error" in item) for item in said] == [False, False, False, False, True, False] and out["asked_to_edit"] == 1
    assert said[0]["result"]["applied"] is False and said[1]["result"] == [{"yes": 1}, None, None] and said[3]["result"] == {"success": False}
    assert {name: (folder / name).read_text(encoding="utf-8") for name in FILES} == FILES


def test_problems_of_each_file(folder: Path) -> None:
    out = talk(folder, "good", problems=True)
    assert sorted(out["problems"]) == sorted(FILES) and out["state"] == "DONE" and out["unsettled"] == []
    assert out["problems"]["a.py"][0][:6] == [0, 0, 0, 1, 1, "=cmd()"]


def test_a_file_without_an_answer_is_never_a_file_without_problems(folder: Path) -> None:
    out = talk(folder, "partial", problems=True)
    assert out["state"] == "DIED" and list(out["problems"]) == ["a.py"]
    assert talk(folder, "unchanged", problems=True)["problems"] == {}
    bad = talk(folder, "bad-range", problems=True)
    assert bad["unusable"] == 9 and all(len(found) == 1 for found in bad["problems"].values())


def test_too_many_results_are_cut_and_said(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inside, "ANSWER_MAX", 300)
    out = talk(folder, "good", problems=True)
    assert out["full"] is True and "p.py" not in out["problems"]
