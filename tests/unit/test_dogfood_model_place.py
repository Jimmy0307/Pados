# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence of a local model counts only in the words of the runtime of this run, about this model, after the question."""
from __future__ import annotations

import io
import json
import os
import tarfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from scripts.dogfood import continuous_e2e, meaning_e2e, model_place, picture_e2e, scenarios

DIGEST = "sha256:" + "a" * 64
ROW = {"name": "small:1b", "digest": "a" * 64, "size": 1000, "size_vram": 1000, "expires_at": "2026-12-26T10:05:00Z"}
GPU = {"place": "GPU", "from": "GET /control/models, OWN_MEMORY"}


def test_the_place_is_what_ollama_says() -> None:
    assert [model_place.place_of(10, on_card) for on_card in (0, 4, 10)] == ["CPU", "PARTLY_GPU", "GPU"]
    passed, detail = model_place.judged(None, ROW, DIGEST, GPU)
    assert passed and (detail["ran_on"], detail["size_vram_bytes"], detail["why"]) == ("GPU", 1000, None)


@pytest.mark.parametrize(("before", "after", "said", "why"), [
    (None, None, GPU, "MODEL_NOT_LOADED"),
    (None, {**ROW, "digest": "b" * 64}, GPU, "OTHER_DIGEST"),
    (None, {**ROW, "size": 0, "size_vram": 0}, GPU, "SIZE_NOT_STATED"),
    (ROW, ROW, GPU, "NOT_USED_BY_THIS_QUESTION"),  # loaded before, and this question did not reach it
    (None, {**ROW, "size_vram": 0}, GPU, "ANOTHER_PLACE_THAN_PADOS_SAYS"),  # the fault of the exclusive flow
    (None, ROW, {"place": "CPU"}, "ANOTHER_PLACE_THAN_PADOS_SAYS"), (None, ROW, {"place": "UNKNOWN"}, "ANOTHER_PLACE_THAN_PADOS_SAYS"),
    (None, ROW, {}, "ANOTHER_PLACE_THAN_PADOS_SAYS")])
def test_a_statement_that_does_not_fit_fails(before: Any, after: Any, said: dict[str, str], why: str) -> None:
    passed, detail = model_place.judged(before, after, DIGEST, said)
    assert not passed and detail["why"] == why


def test_a_model_on_the_processor_passes_only_when_pados_says_so() -> None:
    assert model_place.judged(None, {**ROW, "size_vram": 0}, DIGEST, {"place": "CPU"})[0]


def test_the_memory_of_the_whole_card_is_no_word_of_pados_about_the_model() -> None:
    models = [{"model_ref": "ollama/small", "memory": {"basis": "WHOLE_CARD", "mib": 9000}}]
    assert "weak" in model_place.page_place(models, "ollama/small", "CUDA")
    models = [{"model_ref": "ollama/small", "memory": {"basis": "PROCESSOR_ONLY"}}, {"model_ref": "ollama/other", "memory": {"basis": "OWN_MEMORY"}}]
    assert model_place.page_place(models, "ollama/small", "CUDA") == {"place": "CPU", "from": "GET /control/models, PROCESSOR_ONLY"}


NOW = time.time()
SAID = {"source": "ollama /api/ps", "pid": 7, "process_began": 100.0, "model": "small:1b", "digest": DIGEST,
        "observed_at": datetime.fromtimestamp(NOW, UTC).isoformat()}


@pytest.mark.parametrize(("change", "why"), [
    ({}, None), ({"source": "nvidia-smi"}, "NOT_THE_WORDS_OF_THE_RUNTIME"), ({"pid": 8}, "ANOTHER_PROCESS"), ({"pid": None}, "ANOTHER_PROCESS"),
    ({"process_began": 500.0}, "ANOTHER_PROCESS"),  # the same number, given to another program later
    ({"model": "other:1b"}, "ANOTHER_MODEL"), ({"digest": "sha256:" + "b" * 64}, "ANOTHER_MODEL"), ({"digest": None}, "ANOTHER_MODEL"),
    ({"observed_at": (datetime.fromtimestamp(NOW, UTC) - timedelta(hours=1)).isoformat()}, "ANOTHER_TIME"), ({"observed_at": None}, "NO_TIME")])
def test_the_runner_takes_only_a_statement_about_this_run(change: dict[str, Any], why: str | None) -> None:
    assert model_place.not_of_this_run({**SAID, **change}, servers={7: 100.0}, model="small:1b", digest=DIGEST, started=NOW - 10, ended=NOW + 10) == why


class _Ollama:
    def processes(self) -> dict[int, float]:
        return {7: 100.0}


@pytest.mark.parametrize(("steps", "state", "place"), [
    ([{"step": model_place.STEP, "status": "PASS", "detail": SAID}], "PASS", None),
    ([{"step": model_place.STEP, "status": "PASS", "detail": {**SAID, "pid": os.getpid()}}], "FAILED", "ANOTHER_PROCESS"),
    ([], "FAILED", "NOT_SAID")])
def test_a_flow_with_a_local_model_passes_only_with_its_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: list[dict[str, Any]],
                                                              state: str, place: str | None) -> None:
    world = object.__new__(scenarios.Scenarios)
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"profile": {"artifact": {"artifact_ref": "small:1b", "manifest_digest": DIGEST}}}), encoding="utf-8")
    world.out, world.results, world.program, world.values = tmp_path, {}, {}, {"profile": str(profile)}
    world.ollama = _Ollama()  # type: ignore[assignment]
    monkeypatch.setattr(scenarios.Scenarios, "installed_files", lambda _self: {})
    now = datetime.now(UTC).isoformat()  # not the time of the import: other tests can run for minutes in between
    steps = [{**item, "detail": {**item["detail"], "observed_at": now}} for item in steps]
    folder = tmp_path / "flows" / "chat"
    folder.mkdir(parents=True)
    (folder / "CHAT_E2E_RESULT.json").write_text(json.dumps({"steps": [{"step": scenarios.ORIGIN, "status": "PASS"}, *steps]}), encoding="utf-8")
    done = world.judge("chat", scenarios.FLOWS["chat"], 0, 60)
    assert (done["state"], done["model_place"]["refused"]) == (state, place)
    assert world.results["chat"][model_place.STEP] == state


def test_the_questions_of_the_search_by_meaning_share_no_word_with_any_document() -> None:
    assert not any(meaning_e2e.shared_words(question) for question in (*meaning_e2e.QUESTIONS, *meaning_e2e.KNOWN_MISSES))
    assert meaning_e2e.shared_words("When does the ferry depart?") == {"ferry"}


HIT = {"file_name": "a.md", "keyword_score": None, "similarity": 0.5}
FOUND = {"mode": "HYBRID", "semantic_unavailable": None, "results": [HIT]}


@pytest.mark.parametrize("change", [
    {"mode": "KEYWORD"}, {"semantic_unavailable": "MODEL_DIR_MISSING"}, {"results": []}, {"results": [{**HIT, "keyword_score": 1.2}]},
    {"results": [{**HIT, "similarity": None}]}, {"results": [{**HIT, "file_name": "b.md"}, HIT]}])
def test_a_result_that_a_word_could_explain_is_not_by_meaning(change: dict[str, Any]) -> None:
    assert meaning_e2e.by_meaning(FOUND, "a.md")
    assert not meaning_e2e.by_meaning({**FOUND, **change}, "a.md")


def test_the_place_of_the_embedding_model_is_read_from_the_libraries_of_its_process() -> None:
    engine = r"C:\models\engine\onnxruntime\capi\onnxruntime.dll"
    assert meaning_e2e.ran_on([engine], r"C:\models") == "CPU"
    assert meaning_e2e.ran_on([engine], r"C:\mod") == meaning_e2e.ran_on([], r"C:\models") == "UNKNOWN"
    assert meaning_e2e.ran_on([engine, r"C:\Windows\System32\nvcuda64.dll"], r"C:\models") == "GPU"


def test_the_digits_of_a_picture_are_new_and_exact() -> None:
    drawn = picture_e2e.different_digits(4)
    assert len(set(drawn)) == 4 and all(len(item) == 4 and "0" not in item for item in drawn)
    assert picture_e2e.names("The digits are 4, 0, 7, 1.", "4071") and picture_e2e.names("The word is Harbour", "harbour")
    assert not picture_e2e.names("40712", "4071") and not picture_e2e.names("anything", "")


def test_an_installed_file_that_is_not_the_one_of_the_package_is_named(tmp_path: Path) -> None:
    files = {"package.json": b'{"name": "@pados-ai/cli"}', "bin/pados.js": b"start"}
    package = tmp_path / "pados-ai-cli-1.tgz"
    with tarfile.open(package, "w:gz") as target:
        for name, content in files.items():
            item = tarfile.TarInfo(f"package/{name}")
            item.size = len(content)
            target.addfile(item, io.BytesIO(content))
    for name, content in files.items():
        (tmp_path / "cli" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "cli" / name).write_bytes(content)
    assert continuous_e2e.not_from([package], tmp_path) == ([], 2)
    (tmp_path / "cli" / "bin" / "pados.js").write_bytes(b"another program")
    assert continuous_e2e.not_from([package], tmp_path) == (["cli/package/bin/pados.js"], 2)
    assert continuous_e2e.not_from([], tmp_path) == ([], 0)


def test_a_backup_that_can_be_read_is_not_sealed(tmp_path: Path) -> None:
    path = tmp_path / "a.padosbak"
    path.write_bytes(b"PADOSBK1" + bytes(200_000))
    assert continuous_e2e.is_sealed(path)
    for data in (b"PK\x03\x04" + bytes(200_000), b"PADOSBK1" + bytes(200_000) + b"PGDMP", b"PADOSBK1"):
        path.write_bytes(data)
        assert not continuous_e2e.is_sealed(path)
