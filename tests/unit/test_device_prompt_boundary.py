"""What leaves this computer for a device: the approved objective and the approved material, whatever else a job holds.

The test fills every field of the handoff and of the context packet with its own mark, also fields that do not exist
today. So a field added later is found here when it reaches the prompt.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pados.worker import service
from pados.worker.handoff import build_handoff, stable_json
from pados.worker.schemas import WorkerHandoff

OBJECTIVE, REQUEST_TEXT, DOCUMENT = "Summarize the approved note", "The approved request words", "Words of the document"
DEVICE = "device:lcn-" + "0" * 20
PACKET_KEYS = ("verified_facts", "locked_decisions", "known_failures", "relevant_artifacts", "provenance",
               "procedural_memory", "confirmed_memories", "project_memory", "conversation", "a_field_of_next_year")


class Recorder:
    """Stands for the device: keeps exactly what the worker gives it."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.last_evidence = None

    async def chat(self, messages: list[dict[str, Any]], **_: Any) -> str:
        self.prompts.append(json.dumps(messages, ensure_ascii=False))
        return "Done."


def _mark(name: str) -> str:
    return f"MARK-{name}-PRIVATE"


def _handoff(folder: Path) -> Path:
    single = {"provenance", "a_field_of_next_year"}
    packet: dict[str, Any] = {key: {"note": _mark(key)} if key in single else [{"text": _mark(key), "title": _mark(key)}]
                              for key in PACKET_KEYS}
    request = {"title": _mark("title"), "body": json.dumps({"request_text": REQUEST_TEXT, "other": _mark("body")}),
               "created_by": _mark("created_by"), "extra": _mark("extra")}
    made = build_handoff(job_id="j", project_id="p", request=request, context_packet={"context_packet": packet},
                         allowed_actions=[_mark("allowed")], prohibited_actions=[_mark("prohibited")],
                         allowed_paths=[_mark("path")], validation_commands=[_mark("command")])
    document = {name: _mark(name) if isinstance(value, str) else value
                for name, value in made.model_dump(mode="json").items()}
    assert set(document) == set(WorkerHandoff.model_fields)
    path = folder / "handoff.json"
    path.write_text(stable_json({**document, "memories": [_mark("memories")]}), encoding="utf-8")
    return path


def _asked(folder: Path, worker_id: str, **route: str) -> str:
    recorder = Recorder()
    job = {"id": "j", "project_id": "p", "worker_id": worker_id, "route_payload": {"context_query": OBJECTIVE, "surface": "TASK_LOOP", **route}}
    call = service._ModelCall(provider=recorder, intent=None, timeout=30)  # type: ignore[arg-type]
    result = service._call_model(call, job=job, handoff_path=_handoff(folder), artifact_dir=folder)
    assert result["status"] == "SUCCEEDED", result
    return recorder.prompts[0]


def test_only_the_objective_and_the_request_text_reach_a_device(tmp_path: Path) -> None:
    sent = _asked(tmp_path, DEVICE)
    assert OBJECTIVE in sent and REQUEST_TEXT in sent
    assert "MARK-" not in sent


def test_words_of_a_direct_route_are_not_approved_and_stay_here(tmp_path: Path) -> None:
    """``POST /control/work-requests/{id}/route`` takes free words; the approval showed the title of the request."""
    sent = _asked(tmp_path, DEVICE, surface="CONTROL_API", context_query="MARK-free words")
    assert "MARK-free words" not in sent and _mark("title") in sent and REQUEST_TEXT in sent
    assert "MARK-free words" in _asked(tmp_path, "ollama-local", surface="CONTROL_API", context_query="MARK-free words")


def test_the_model_of_this_computer_still_gets_its_context(tmp_path: Path) -> None:
    sent = _asked(tmp_path, "ollama-local")
    assert _mark("verified_facts") in sent and _mark("locked_decisions") in sent
    assert _mark("procedural_memory") in sent


def test_the_documents_of_the_request_are_approved_material(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "model_material", lambda _folder, words: f"{words}\n{DOCUMENT}")
    assert DOCUMENT in _asked(tmp_path, DEVICE)
