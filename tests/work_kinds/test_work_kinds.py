# SPDX-License-Identifier: AGPL-3.0-only
"""The registry, the typed inputs, the runner process and the reference kinds. No database."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from pados.enterprise.classification import DataClassification
from pados.packs.extraction.work_kinds import to_csv, to_markdown
from pados.packs.problem_solving.work_kinds import eight_d
from pados.project_knowledge import parsers
from pados.project_knowledge.documents import SOURCE_KEY
from pados.project_knowledge.exact import _source
from pados.project_knowledge.extraction import _units
from pados.project_knowledge.publishing import normalized
from pados.project_knowledge.units import Unit
from pados.project_knowledge.errors import KnowledgeError
from pados.work_kinds import inputs, registry, runner
from pados.work_kinds.contract import Document, Label, Outcome, OutputFile, Passage, Runs, ToolInput, ToolResult, WorkKind
from pados.work_kinds.inputs import InputRefused
from pados.worker.command import TOOL_NOT_INSTALLED, build_argv, run_registered_command, unavailable
from pados.worker.schemas import CommandInvocation
from tests.project_knowledge.files import xlsx

INTERNAL = DataClassification.INTERNAL


def document(name: str, data: str | bytes) -> Document:
    """The document as a tool gets it: read by the real parser and with the white space that the import really stores."""
    raw = data.encode() if isinstance(data, str) else data
    kind = {"csv": "csv", "xlsx": "xlsx", "md": "markdown", "txt": "text", "dxf": "dxf"}[name.rsplit(".", 1)[1]]
    parsed = parsers.parse(kind, raw)
    units = _units([[unit.anchor, unit.section, unit.text, unit.source] for unit in parsed.units])  # as the worker sends it
    label = {"csv": "CSV", "xlsx": "Excel", "markdown": "Markdown", "text": "Text", "dxf": "DXF"}[kind]
    return Document("d-1", 1, name, name, label, hashlib.sha256(raw).hexdigest(),
                    tuple(Passage(number, unit.anchor, unit.section, normalized(unit), kept(unit))
                          for number, unit in enumerate(units, start=1)), tuple(parsed.warnings))


def kept(unit: Unit) -> Any:
    """What ``exact_version`` gives back for the stored unit."""
    stored = {"anchor": {**unit.anchor, SOURCE_KEY: unit.source}, "text_content": unit.text}
    return _source(json.loads(json.dumps(stored)))


def given(field: str = "", *documents: Document, **values: Any) -> ToolInput:
    return ToolInput("Title", "Text", values, {field: documents} if field else {})


class Reader:
    def __init__(self, **change: Any) -> None:
        self.change = change

    def exact_version(self, project_id: str, document_id: str, version: int) -> dict[str, Any]:
        if document_id == "gone":
            raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
        return {"document_id": document_id, "version": version, "title": "Plan", "file_name": "plan.md",
                "format": "Markdown", "sha256": "a" * 64, "text_sha256": "b" * 64, "characters": 9000,
                "classification": "INTERNAL",
                "units": [{"number": 1, "anchor": {"kind": "page", "page": 1}, "section": None, "text": "x" * 9000,
                           "source": "x" * 9000}], "source_sha256": "d" * 64, "warnings": [],
                **self.change}


def kind(name: str) -> WorkKind:
    found = registry.work_kind(name)
    assert found is not None
    return found


def bound(name: str, raw: dict[str, Any], reader: Reader | None = None) -> dict[str, Any]:
    return inputs.bind(kind(name), raw, project_id="p", level=lambda: INTERNAL, reader=reader or Reader())


# --- registry ---------------------------------------------------------------------------------------------------------
def test_packs_add_kinds_and_core_names_none() -> None:
    found = registry.discover()
    assert found.problems == ()
    assert {"CHECK_LINKS", "SUMMARIZE", "DOCUMENT_TO_MARKDOWN", "SPREADSHEET_TO_CSV", "EIGHT_D_REPORT"} <= set(found.kinds)
    core = Path(registry.__file__).parent
    assert not [path for path in core.glob("*.py") if "pados.packs" in path.read_text(encoding="utf-8")]


def test_every_kind_has_a_view_the_form_can_draw_and_its_own_command() -> None:
    kinds = registry.discover().kinds.values()
    for item in kinds:
        view = json.loads(json.dumps(registry.kind_view(item)))
        assert view["label"]["zh"] and view["label"]["en"] and "tool" not in view
    commands = [registry.command_id(item) for item in kinds if item.runs is Runs.TOOL]
    assert len(set(commands)) == len(commands)
    assert registry.kind_of_command("kind_nothing") is None and registry.kind_of_command("python_version") is None


# --- typed inputs -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("name", "raw", "code"), [
    ("DOCUMENT_TO_MARKDOWN", {}, "WORK_INPUT_MISSING: documents"),
    ("DOCUMENT_TO_MARKDOWN", {"documents": [{"document_id": "a", "version": True}]}, "WORK_INPUT_INVALID"),
    ("DOCUMENT_TO_MARKDOWN", {"documents": [{"document_id": "a", "version": 1}] * 2}, "WORK_INPUT_INVALID"),
    ("DOCUMENT_TO_MARKDOWN", {"documents": [{"document_id": "gone", "version": 1}]}, "WORK_DOCUMENT_NOT_FOUND"),
    ("SPREADSHEET_TO_CSV", {"document": [{"document_id": "a", "version": 1}]}, "WORK_DOCUMENT_FORMAT_NOT_SUPPORTED"),
    ("DOCUMENT_TO_MARKDOWN", {"documents": [], "path": "C:/x"}, "WORK_INPUT_INVALID: path"),
    ("EIGHT_D_REPORT", {"facts": [{"section": "D9", "fact": "x", "kind": "DOCUMENT"}], "language": "zh"}, "facts 1: section"),
    ("EIGHT_D_REPORT", {"facts": [{"section": "D1", "fact": "", "kind": "DOCUMENT"}], "language": "zh"}, "WORK_INPUT_MISSING"),
])
def test_wrong_inputs_are_refused_with_the_field(name: str, raw: dict[str, Any], code: str) -> None:
    with pytest.raises(InputRefused, match=code):
        bound(name, raw)


def test_a_document_stricter_than_the_project_is_refused() -> None:
    with pytest.raises(InputRefused, match="WORK_DOCUMENT_ABOVE_PROJECT_LEVEL"):
        bound("SUMMARIZE", {"documents": [{"document_id": "a", "version": 1}]}, Reader(classification="RESTRICTED"))


def body(name: str, values: dict[str, Any]) -> str:
    item = kind(name)
    step = {"kind": name, "kind_version": item.version, "title": "T", "text": "words", "values": values,
            "digest": inputs.digest(name, values)}
    return json.dumps({"work": {"schema": inputs.SCHEMA, "steps": {"1": step}}})


def write(folder: Path, text: str, reader: Reader) -> dict[str, Any]:
    path = inputs.write_job_inputs(folder, text, 1, project_id="p", level=INTERNAL, reader=lambda: reader)
    assert path is not None
    return dict(json.loads(path.read_text(encoding="utf-8")))


def test_the_step_gets_exactly_what_was_bound_or_a_refusal(tmp_path: Path) -> None:
    values = bound("DOCUMENT_TO_MARKDOWN", {"documents": [{"document_id": "a", "version": 2}]})
    text = body("DOCUMENT_TO_MARKDOWN", values)
    assert write(tmp_path, text, Reader())["documents"]["documents"][0]["version"] == 2
    assert write(tmp_path, text, Reader(text_sha256="c" * 64))["refused"] == "WORK_DOCUMENT_CHANGED"
    assert write(tmp_path, text, Reader(source_sha256="c" * 64))["refused"] == "WORK_DOCUMENT_CHANGED"
    # The same bytes and text, but stored by an earlier parser: nobody changed the document.
    assert write(tmp_path, text, Reader(source_sha256=None))["refused"] == "WORK_DOCUMENT_IMPORT_AGAIN"
    assert write(tmp_path, text, Reader(source_sha256=None, text_sha256="c" * 64))["refused"] == "WORK_DOCUMENT_CHANGED"
    assert write(tmp_path, text, Reader(classification="RESTRICTED"))["refused"] == "WORK_DOCUMENT_ABOVE_PROJECT_LEVEL"
    assert write(tmp_path, text.replace('"version": 2', '"version": 3'), Reader())["refused"] == "WORK_INPUT_DIGEST_MISMATCH"
    assert inputs.write_job_inputs(tmp_path, "plain text", 1, project_id="p", level=INTERNAL, reader=Reader) is None


def test_a_database_that_is_away_is_not_a_result(tmp_path: Path) -> None:
    class Away(Reader):
        def exact_version(self, project_id: str, document_id: str, version: int) -> dict[str, Any]:
            raise KnowledgeError("KNOWLEDGE_UNAVAILABLE")

    values = bound("DOCUMENT_TO_MARKDOWN", {"documents": [{"document_id": "a", "version": 2}]})
    with pytest.raises(KnowledgeError):
        write(tmp_path, body("DOCUMENT_TO_MARKDOWN", values), Away())


def test_the_model_gets_a_bounded_part_and_is_told(tmp_path: Path) -> None:
    values = bound("SUMMARIZE", {"documents": [{"document_id": "a", "version": 1}]})
    assert inputs.left_out(values) == ["Plan"]
    write(tmp_path, body("SUMMARIZE", values), Reader())
    material = inputs.model_material(tmp_path, "my words")
    assert material.startswith("my words") and "only the first 6000 of 9000 characters" in material
    assert len(material) < 6200
    write(tmp_path, body("SUMMARIZE", values), Reader(sha256="d" * 64))
    with pytest.raises(InputRefused, match="WORK_DOCUMENT_CHANGED"):
        inputs.model_material(tmp_path, "my words")


# --- the runner process -----------------------------------------------------------------------------------------------
def test_a_kind_runs_in_its_own_process_and_reports_its_files(tmp_path: Path) -> None:
    values = bound("DOCUMENT_TO_MARKDOWN", {"documents": [{"document_id": "a", "version": 1}]})
    write(tmp_path, body("DOCUMENT_TO_MARKDOWN", values), Reader())
    result = run_registered_command(CommandInvocation(command_id="kind_document_to_markdown", working_directory=tmp_path,
                                                      timeout_seconds=60, job_folder=tmp_path), project_root=tmp_path)
    assert result["status"] == "SUCCEEDED" and json.loads(str(result["stdout"]))["outcome"] == "COMPLETE"
    listed = json.loads(str(result["stderr"]))["files"][0]
    data = (tmp_path / "outputs" / "documents.md").read_bytes()
    assert listed["sha256"] == hashlib.sha256(data).hexdigest() and data.startswith(b"# Plan")


def test_a_refused_input_is_a_result_and_not_a_crash(tmp_path: Path) -> None:
    (tmp_path / "inputs.json").write_text(json.dumps({"refused": "WORK_DOCUMENT_CHANGED"}), encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", runner.__file__, "kind_document_to_markdown", str(tmp_path)],
                          capture_output=True, text=True, check=False, timeout=60)
    assert done.returncode == 0 and json.loads(done.stdout)["outcome"] == "UNRESOLVED"
    assert json.loads(done.stderr)["error"] == "WORK_DOCUMENT_CHANGED"


def test_a_tool_can_not_leave_files_it_did_not_declare(tmp_path: Path) -> None:
    label = Label("a", "a")
    rogue = WorkKind("ROGUE", "1", label, label, Runs.TOOL, outputs=(OutputFile("a.txt", "text/plain", label),),
                     tool=lambda _: ToolResult(Outcome.COMPLETE, {"a.txt": b"", "../b.txt": b"x"}))
    (tmp_path / "inputs.json").write_text(json.dumps({"title": "", "text": "", "values": {}, "documents": {}}))
    with pytest.raises(runner.ToolRefused, match="WORK_OUTPUT_NOT_AS_DECLARED"):
        runner.run(rogue, tmp_path)
    assert not (tmp_path / "outputs").exists()


def test_only_known_commands_with_a_job_folder_run(tmp_path: Path) -> None:
    for command, folder in (("kind_nothing", tmp_path), ("kind_document_to_markdown", None)):
        with pytest.raises(PermissionError, match="unknown command"):
            build_argv(CommandInvocation(command_id=command, working_directory=tmp_path, timeout_seconds=5,
                                         job_folder=folder), project_root=tmp_path)


def test_a_developer_tool_that_is_not_installed_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pados.worker.command.find_spec", lambda name: None)
    assert unavailable("ruff_check") == unavailable("pytest_targeted") == TOOL_NOT_INSTALLED
    assert unavailable("python_version") is None and unavailable("markdown_reference_check") is None
    result = run_registered_command(CommandInvocation(command_id="ruff_check", working_directory=tmp_path,
                                                      timeout_seconds=5), project_root=tmp_path)
    assert (result["status"], result["error_code"]) == ("FAILED", TOOL_NOT_INSTALLED)


def test_a_tool_that_would_run_code_of_the_project_never_runs_here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pados.worker.command.find_spec", lambda name: object())
    marker = tmp_path / "ran.txt"
    for name in ("ruff", "pytest"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("", encoding="utf-8")
        (tmp_path / name / "__main__.py").write_text(f"open({str(marker)!r}, 'w').write('x')", encoding="utf-8")
    for command in ("ruff_check", "pytest_targeted"):
        result = run_registered_command(CommandInvocation(command_id=command, working_directory=tmp_path, timeout_seconds=30),
                                        project_root=tmp_path)
        assert (result["status"], result["error_code"]) == ("FAILED", "COMMAND_RUNS_ONLY_AS_A_PROJECT_CHECK")
    assert not marker.exists()


# --- extraction -------------------------------------------------------------------------------------------------------
def table(result: ToolResult) -> list[list[str]]:
    return list(csv.reader(io.StringIO(result.files["table.csv"].decode("utf-8-sig"))))


def test_markdown_names_version_digest_and_place() -> None:
    source = document("plan.md", "# Aim\n\nShip it.\n")
    result = to_markdown(given("documents", source))
    text = result.files["documents.md"].decode()
    assert result.outcome is Outcome.COMPLETE and source.sha256 in text and "Ship it." in text and "<!-- lines 1-" in text


def test_a_csv_comes_back_cell_by_cell() -> None:
    rows = [["name", "note", "amount"], ["Ann", "two\nlines", "-3"], ["Bo", "", "=1+1"]]
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    result = to_csv(given("document", document("t.csv", out.getvalue())))
    assert result.outcome is Outcome.COMPLETE
    assert table(result) == [rows[0], rows[1], ["Bo", "", "'=1+1"]]  # a formula stays text, a number stays a number
    assert result.evidence["guarded_cells"] == 1


def test_a_cell_that_looks_like_the_separator_stays_one_cell() -> None:
    result = to_csv(given("document", document("t.csv", "a,b\n1,x | b: y\n")))
    assert table(result) == [["a", "b"], ["1", "x | b: y"]] and result.outcome is Outcome.COMPLETE


def test_a_sheet_keeps_empty_cells_in_place() -> None:
    sheet = xlsx('<row r="1"><c r="A1" t="str"><v>a</v></c><c r="C1" t="str"><v>c</v></c></row>'
                 '<row r="2"><c r="B2" t="str"><v>line\nmore</v></c><c r="C2"><v>5</v></c></row>')
    result = to_csv(given("document", document("t.xlsx", sheet)))
    assert table(result) == [["a", "", "c"], ["", "line\nmore", "5"]] and result.outcome is Outcome.COMPLETE


def test_markdown_keeps_its_white_space() -> None:
    source = "# T\n\n```\ndef f():\n    return  1\n```\n"
    assert source.strip("\n") in to_markdown(given("documents", document("t.md", source))).files["documents.md"].decode()


def test_a_document_without_its_exact_cells_is_refused_when_it_is_chosen() -> None:
    chosen = {"document": [{"document_id": "a", "version": 1}]}
    with pytest.raises(InputRefused, match="WORK_DOCUMENT_IMPORT_AGAIN: Plan"):
        bound("SPREADSHEET_TO_CSV", chosen, Reader(format="CSV", source_sha256=None))
    assert bound("SPREADSHEET_TO_CSV", chosen, Reader(format="CSV"))["document"][0]["source_sha256"] == "d" * 64


# --- 8D ---------------------------------------------------------------------------------------------------------------
def facts(*sections: str) -> list[dict[str, str]]:
    return [{"section": item, "fact": f"Fact for {item}", "kind": "OBSERVATION", "source": "line 3"} for item in sections]


def test_8d_is_complete_only_with_every_discipline() -> None:
    whole = eight_d(given(facts=facts(*(f"D{n}" for n in range(1, 9))), language="en"))
    assert whole.outcome is Outcome.COMPLETE and "## D4 Root cause" in whole.files["8d-report.md"].decode()
    part = eight_d(given(facts=facts("D1", "D2", "D2"), language="zh"))
    assert part.outcome is Outcome.PARTIAL and part.evidence["open_sections"] == ["D3", "D4", "D5", "D6", "D7", "D8"]
    assert "待補" in part.files["8d-report.md"].decode()


def test_8d_text_can_not_become_markup_and_is_reproducible() -> None:
    rows = [{**facts("D2")[0], "fact": "<script>x</script> [a](http://b)"}]
    first, second = (eight_d(given(facts=rows, language="en")) for _ in range(2))
    assert "<script>" not in first.files["8d-report.md"].decode().replace("\\<", "") and first == second
    assert asdict(kind("EIGHT_D_REPORT").label)["en"].startswith("8D")
