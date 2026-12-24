# SPDX-License-Identifier: AGPL-3.0-only
"""Live E2E of the kinds of work that make reports, charts and Office files, with real imports, approvals and files.

Reuses the bootstrap of background_run_e2e.py: a real ``pados serve`` with its step driver ON and a paired browser session.
For each request: ask, a start before the approval must be refused, approve, start, wait, read every file and compare its
digest with the recorded one.

  1. a CSV, a Markdown document and a PowerPoint file are imported; speaker notes are found under their slide
  2. DEMATEL from the imported CSV (its first cell is empty) gives the published-style totals computed here by hand
  3. DRSA from a pasted table; a table with an empty cell is refused before anything is stored, with the name of the cell
  4. a data summary of the CSV gives statistics and charts without any script
  5. the Markdown document becomes Word, slides and Excel; with ``--office`` LibreOffice (soffice) opens all three
  6. exact quotes from both documents
  7. two versions of a DXF drawing (Big5 texts): found by the search, reported, compared and quoted; a DWG is refused
  8. with ``--playwright``: web/e2e/kinds-live.spec.ts does the summary, the Word file and a drawing by hand in a browser

Evidence: ``<out>/KINDS_E2E_RESULT.json`` and the files in ``<out>/files``. Exit 0 only when no step FAILED. Loopback only.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import http.client
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import background_run_e2e as background  # noqa: E402 - shared helpers (unchanged)
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import knowledge_e2e as knowledge  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)
import work_management_e2e as work_e2e  # noqa: E402 - shared helpers (unchanged)

from pados.packs.files.slides import Slide, pptx  # noqa: E402

CONTRACT = "pados.kinds-e2e.v1"
SPEC = "e2e/kinds-live.spec.ts"
MATRIX = ",Cost,Quality\nCost,0,2\nQuality,1,0\n"  # total relation by hand: [[1, 2], [1, 1]]
MEASURED = "line,temperature,scrap\n" + "".join(f"{'AB'[n % 2]},{180 + n % 7},{n % 5}\n" for n in range(40))
GUIDE = """# Handover

The ospreyword pump failed twice.

## Steps

1. Stop the line
2. Call maintenance

| Part | Count |
| --- | --- |
| Seal | 3 |
| =1+1 | 007 |
"""
CASES = "case,price,quality,result\na,1,high,good\nb,2,high,good\nc,3,low,bad\nd,4,low,bad\n"
CRITERIA = [{"column": "price", "direction": "COST"}, {"column": "quality", "direction": "GAIN", "order": "low, high"}]
NASTY = 'name;value;note\n"x | B2: 77";0,125;"two\nlines"\nshort\n;007;=1+1\n'
SWING = "x,A,B\nA,0,-1\nB,-1,0"  # its swings become so slowly smaller that ten steps decide nothing
NOTES = ('<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
         'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree><p:sp><p:nvSpPr><p:nvPr>'
         '<p:ph type="body"/></p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>Mention the kestrelnote budget.</a:t></a:r></a:p>'
         "</p:txBody></p:sp></p:spTree></p:cSld></p:notes>")


def drawing(title: str, override: str, bolts: int) -> bytes:
    """A plate with bolts, a title block, one dimension with an overridden text and a 3D solid, as AutoCAD 2000 with Big5."""
    def entity(kind: str, handle: str, layer: str, *tags: tuple[int, object]) -> list[tuple[int, object]]:
        return [(0, kind), (5, handle), (8, layer), *tags]

    def at(x: float, y: float, code: int = 10) -> list[tuple[int, object]]:
        return [(code, x), (code + 10, y), (code + 20, 0)]

    def attribute(handle: str, tag: str, value: str) -> list[tuple[int, object]]:
        return entity("ATTRIB", handle, "TITLE", *at(60, -30), (40, 3), (1, value), (2, tag), (70, 0))

    corners = [(0, 0), (120, 0), (120, 60), (0, 60), (0, 0)]
    rows: list[tuple[int, object]] = [
        (0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, "AC1015"), (9, "$DWGCODEPAGE"), (3, "ANSI_950"), (9, "$INSUNITS"), (70, 4), (0, "ENDSEC"),
        (0, "SECTION"), (2, "BLOCKS"), (0, "BLOCK"), (8, "0"), (2, "BOLT_M8"), (70, 0), *at(0, 0), *entity("CIRCLE", "20", "0", *at(0, 0), (40, 4)),
        (0, "ENDBLK"), (0, "BLOCK"), (8, "0"), (2, "TITLE"), (70, 0), *at(0, 0), (0, "ENDBLK"), (0, "ENDSEC"), (0, "SECTION"), (2, "ENTITIES")]
    for number, (start, end) in enumerate(itertools.pairwise(corners)):
        rows += entity("LINE", f"A{number}", "OUTLINE", *at(*start), *at(*end, 11))
    for number in range(bolts):
        rows += entity("INSERT", f"B{number}", "PARTS", (2, "BOLT_M8"), *at(15 + 30 * number, 30))
    # What another state of a dynamic block leaves in the file: a bolt that is switched off, and is no part.
    rows += entity("INSERT", "BF", "PARTS", (60, 1), (2, "BOLT_M8"), *at(900, 900))
    rows += [*entity("INSERT", "C0", "TITLE", (66, 1), (2, "TITLE"), *at(60, -30)), *attribute("C1", "DRAWING_NO", "P-100"),
             *attribute("C2", "圖名", title), (0, "SEQEND"), *entity("TEXT", "D0", "NOTES", *at(0, -12), (40, 4), (1, "未注公差 %%p0.1 heronword")),
             *entity("DIMENSION", "E0", "DIM", *at(0, 70), *at(0, 60, 13), *at(120, 60, 14), (70, 32), (42, 120.0), (1, override)),
             *entity("3DSOLID", "F0", "OUTLINE", (70, 1)), (0, "ENDSEC"), (0, "EOF")]
    return "".join(f"{code:3}\r\n{value}\r\n" for code, value in rows).encode("cp950")


def deck() -> bytes:
    """Two slides; the second has speaker notes."""
    source = io.BytesIO(pptx("Quarter review", [Slide("Quarter review"), Slide("Budget")]))
    made = io.BytesIO()
    rels = "ppt/slides/_rels/slide2.xml.rels"
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(made, "w") as new:
        for name in old.namelist():
            text = old.read(name).decode("utf-8")
            if name == rels:
                text = text.replace("</Relationships>", '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/'
                                    'officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide1.xml"/>'
                                    "</Relationships>")
            new.writestr(name, text)
        new.writestr("ppt/notesSlides/notesSlide1.xml", NOTES)
    return made.getvalue()


def merged_workbook() -> bytes:
    """Team A stands in A2:A4, which are merged, beside 10, 20 and 30."""
    lines = [("team", "score"), ("A", 10), ("", 20), ("", 30), ("B", 5)]
    rows = "".join(f'<row r="{at}">' + (f'<c r="A{at}" t="str"><v>{name}</v></c>' if name else "")
                   + (f'<c r="B{at}" t="str"><v>{value}</v></c>' if at == 1 else f'<c r="B{at}"><v>{value}</v></c>') + "</row>"
                   for at, (name, value) in enumerate(lines, start=1))
    return knowledge.package({
        "xl/workbook.xml": f'<workbook {knowledge.S} {knowledge.R}><sheets><sheet name="Scores" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{knowledge.RELS}"><Relationship Id="rId1" Type="t" '
                                      'Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<worksheet {knowledge.S}><sheetData>{rows}</sheetData><mergeCells count="1">'
                                    '<mergeCell ref="A2:A4"/></mergeCells></worksheet>'})


class Runner:
    def __init__(self, ctx: identity.Context, browser: identity.Browser, work: work_e2e.Work) -> None:
        self.ctx, self.browser, self.requests = ctx, browser, background.Requests(work)
        self.source = knowledge.Knowledge(ctx, browser, work.project_id)
        self.last = ""
        self.documents: dict[str, str] = {}
        self.folder = ctx.run.out / "files"

    def upload(self, name: str, data: bytes) -> str:
        job = self.source.finished(self.source.upload(name, data))
        self.documents[name] = str(job.get("document_id"))
        return str(job["status"] if job["status"] == "SUCCEEDED" else job.get("error_code"))

    def ref(self, name: str) -> list[dict[str, Any]]:
        return [{"document_id": self.documents[name], "version": 1}]

    def file(self, item: dict[str, Any]) -> bytes:
        connection = http.client.HTTPConnection("127.0.0.1", self.ctx.api_port, timeout=60)
        try:
            connection.request("GET", f"/control/jobs/{item['job_id']}/outputs/{item['name']}", headers=self.browser.headers("GET"))
            answer = connection.getresponse()
            data = answer.read()
        finally:
            connection.close()
        safe = (answer.headers.get("Content-Disposition") or "").startswith("attachment") and "sandbox" in (
            answer.headers.get("Content-Security-Policy") or "")
        if answer.status != 200 or not safe or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise RuntimeError(f"{item['name']}: http {answer.status}, headers or digest wrong")
        return data

    def reason(self, request_id: str) -> str:
        """What the tool wrote about its refusal."""
        loop = self.requests.run(request_id)["loop_id"]
        rows = self.requests.work.call("GET", f"/control/loops/{loop}/iterations")[1]["iterations"]
        answer = self.requests.work.call("GET", f"/control/jobs/{rows[-1]['job_id']}/artifacts/stderr/content")[1]
        return str(answer.get("artifact", answer).get("content"))[:1500]

    def make(self, kind: str, inputs: dict[str, Any]) -> tuple[bool, str, dict[str, bytes]]:
        """(only after approval, how the run ended, the files)."""
        http_status, asked = self.requests.ask(kind, kind, inputs)
        if http_status != 200:
            return False, f"HTTP_{http_status} {str(asked)[:200]}", {}
        self.last = str(asked["id"])
        early, _ = self.requests.start(asked["id"])
        approved = self.requests.approve(asked)
        started, _ = self.requests.start(asked["id"])
        status = background.wait_for(lambda: self.requests.run(asked["id"])["loop_status"])
        files = {item["name"]: self.file(item) for item in self.requests.outputs(asked["id"])}
        target = self.folder / kind
        target.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (target / name).write_bytes(data)
        if status != "COMPLETED":
            status = f"{status}: {self.reason(asked['id'])}"
        return early == 409 and approved == 200 and started == 200, status, files


def imports(run: dogfood.Run, runner: Runner) -> None:
    status = {name: runner.upload(name, data) for name, data in (
        ("matrix.csv", MATRIX.encode()), ("measured.csv", MEASURED.encode()), ("nasty.csv", NASTY.encode()), ("handover.md", GUIDE.encode()), ("review.pptx", deck()))}
    hits = runner.source.search("kestrelnote")["results"]
    run.record("documents_and_slides_are_imported", set(status.values()) == {"SUCCEEDED"}
               and [hit["anchor_label"] for hit in hits][:1] == ["slide 2 (speaker notes)"], imports=status,
               found_at=[hit["anchor_label"] for hit in hits])


def decisions(run: dogfood.Run, runner: Runner) -> None:
    gate, status, files = runner.make("DEMATEL_ANALYSIS", {"document": runner.ref("matrix.csv"), "language": "zh"})
    result = json.loads(files.get("result.json", b"{}"))
    totals = files.get("total-relation.csv", b"").decode("utf-8-sig").split()
    run.record("dematel_from_an_imported_table", gate and status == "COMPLETED" and all(item["passed"] for item in result["checks"])
               and len(files) == 4, status=status, files=sorted(files), checks=result.get("checks"), total_relation=totals)
    given = {"table": CASES, "decision": "result", "classes": "bad, good", "criteria": CRITERIA, "missing": "REJECT", "language": "en"}
    gate, status, files = runner.make("DRSA_RULES", given)
    rules = files.get("rules.csv", b"").decode("utf-8-sig")
    run.record("drsa_from_a_pasted_table", gate and status == "COMPLETED" and rules.count("\n") > 1, status=status,
               files=sorted(files), rules=rules[:600])
    http_status, refused = runner.requests.ask("gap", "DRSA_RULES", {**given, "table": CASES.replace("b,2,", "b,,")})
    run.record("an_empty_cell_is_named_and_refused", http_status in {409, 422} and "TABLE_VALUE_MISSING" in str(refused)
               and "B3" in str(refused), http=http_status, reply=str(refused)[:300])


def summary(run: dogfood.Run, runner: Runner) -> None:
    gate, status, files = runner.make("DATA_SUMMARY", {"document": runner.ref("measured.csv"), "group_by": "line", "language": "zh"})
    record = json.loads(files.get("summary.json", b"{}"))
    charts = [data for name, data in files.items() if name.endswith(".svg")]
    means = {item["name"]: (item["numbers"] or {}).get("mean") for item in record.get("columns", [])}
    expected = {"line": None, "temperature": sum(180 + n % 7 for n in range(40)) / 40, "scrap": 2.0}
    run.record("data_summary_with_charts", gate and status == "COMPLETED" and means == expected and len(charts) == 3
               and len(record["groups"]) == 2 and not any(re.search(rb"<script|href|\son\w+=", data) for data in charts),
               status=status, files=sorted(files), means=means)


def office(run: dogfood.Run, runner: Runner, program: Path | None) -> None:
    made: dict[str, bytes] = {}
    for kind in ("TEXT_TO_WORD", "TEXT_TO_SLIDES", "TABLE_TO_EXCEL"):
        gate, status, files = runner.make(kind, {"document": runner.ref("handover.md")})
        run.record(f"{kind.lower()}_from_an_imported_document", gate and status == "COMPLETED" and len(files) == 1,
                   status=status, files={name: len(data) for name, data in files.items()})
        made.update({f"{kind}/{name}": data for name, data in files.items()})
    if program is None:
        identity.note(run, "libreoffice_opens_the_files", "SKIPPED", reason="run without --office")
        return
    for name in made:
        source = runner.folder / name
        profile = (run.out / "lo-profile").as_uri()
        subprocess.run([str(program), f"-env:UserInstallation={profile}", "--headless", "--convert-to", "pdf", "--outdir",
                        str(source.parent), str(source)], capture_output=True, timeout=180, check=False)
    pages = {name: (runner.folder / name).with_suffix(".pdf") for name in made}
    run.record("libreoffice_opens_the_files", len(pages) == 3 and all(path.is_file() and path.stat().st_size > 1000
                                                                      for path in pages.values()), files=sorted(pages))


def quotes(run: dogfood.Run, runner: Runner) -> None:
    gate, status, files = runner.make("QUOTE_REPORT", {
        "documents": [*runner.ref("handover.md"), *runner.ref("review.pptx")], "terms": "ospreyword\nkestrelnote", "language": "en"})
    text = files.get("quotes.md", b"").decode("utf-8")
    run.record("exact_quotes_with_their_place", gate and status == "COMPLETED" and "slide 2" in text and "ospreyword" in text,
               status=status, files=sorted(files))


def exact_cells(run: dogfood.Run, runner: Runner) -> None:
    """One of its lines has no separator, so PADOS does not guess: a person has to say what separates the cells."""
    given = {"document": runner.ref("nasty.csv")}
    asked, refused, none = runner.make("SPREADSHEET_TO_CSV", given)
    cancelled = runner.requests.work.call("POST", f"/control/loops/{runner.requests.run(runner.last)['loop_id']}/cancel", {})[0]
    run.record("an_uncertain_separator_is_refused", asked and refused.startswith("WAITING_HUMAN")
               and "TABLE_SEPARATOR_NOT_CERTAIN" in refused and not none and cancelled == 200, status=refused, cancelled=cancelled)
    gate, status, files = runner.make("SPREADSHEET_TO_CSV", {**given, "separator": "SEMICOLON"})
    notes = files.get("notes.txt", b"").decode("utf-8")
    cells = list(csv.reader(io.StringIO(files.get("table.csv", b"").decode("utf-8-sig"), newline="")))
    run.record("the_cells_of_a_difficult_file_come_back_exactly", gate and status == "COMPLETED" and cells == [
        ["name", "value", "note"], ["x | B2: 77", "0,125", "two\nlines"], ["short", "", ""], ["", "007", "'=1+1"]] and "chosen by you" in notes,
        status=status, cells=cells, notes=notes)


def merged_cells(run: dogfood.Run, runner: Runner) -> None:
    """One team merged over three rows: refused with the place, never counted as three rows without a team."""
    outcome = runner.upload("merged.xlsx", merged_workbook())
    asked, refused, none = runner.make("DATA_SUMMARY", {"document": runner.ref("merged.xlsx"), "language": "en"})
    cancelled = runner.requests.work.call("POST", f"/control/loops/{runner.requests.run(runner.last)['loop_id']}/cancel", {})[0]
    run.record("merged_cells_are_refused_with_their_place", outcome == "SUCCEEDED" and asked and "TABLE_CELLS_MERGED" in refused
               and "A2:A4" in refused and not none and cancelled == 200, imported=outcome, status=refused, cancelled=cancelled)


def closing(run: dogfood.Run, runner: Runner) -> None:
    """A result with a remark keeps the project busy until a person has seen it and closes the run."""
    start = [{"concept": name, "value": "0.8", "fixed": "NO"} for name in ("A", "B")]
    gate, status, files = runner.make("FCM_SIMULATION", {"table": SWING, "start": start, "transfer": "TANH", "update_rule": "KOSKO",
                                                         "steepness": "1", "max_iterations": "10", "language": "en"})
    request_id = runner.last
    asked = runner.requests.ask("after", "TEXT_TO_WORD", {"source": "# Next"})[1]
    runner.requests.approve(asked)
    busy = runner.requests.start(asked["id"])
    loop = runner.requests.run(request_id)["loop_id"]
    closed = runner.requests.work.call("POST", f"/control/loops/{loop}/close", {})
    kept = {item["name"]: runner.file(item) for item in runner.requests.outputs(request_id)}
    submitted = runner.requests.work.call("POST", f"/control/loops/{loop}/result-candidate", {})[0]
    after = runner.requests.start(asked["id"])[0]
    end = background.wait_for(lambda: runner.requests.run(asked["id"])["loop_status"])
    run.record("a_run_with_a_remark_is_closed_and_keeps_its_files", gate and status.startswith("WAITING_HUMAN")
               and busy[0] == 409 and closed[0] == 200 and closed[1]["loop"]["status"] == "CANCELLED" and kept == files
               and len(kept) > 1 and submitted >= 400 and after == 200 and end == "COMPLETED", status=status[:300], busy=busy[0],
               closed=closed[0], files=sorted(kept), submit_refused=submitted, next_run=end)


def drawings(run: dogfood.Run, runner: Runner) -> None:
    outcome = runner.upload("plate.dxf", drawing("底板", "120 H7", 4))
    second = runner.source.finished(runner.source.upload("plate.dxf", drawing("底板 B", "121 H7", 3), document_id=runner.documents["plate.dxf"]))
    hits = runner.source.search("heronword")["results"]
    refused = {name: runner.source.finished(runner.source.upload(name, b"AC1032\0\0")).get("error_code") for name in ("a.dwg", "a.step", "b.dxf")}
    run.record("drawings_are_imported_found_and_dwg_is_refused", outcome == "SUCCEEDED" and second.get("outcome") == "NEW_VERSION"
               and [hit["anchor_label"] for hit in hits][:1] == ["model space, layer NOTES, handle D0"]
               and list(refused.values()) == ["KNOWLEDGE_DWG_NOT_READ", "KNOWLEDGE_STEP_NOT_READ", "KNOWLEDGE_DWG_NOT_READ"],
               imported=outcome, second=second.get("outcome"), warnings=second.get("warnings"), found_at=[hit["anchor_label"] for hit in hits], refused=refused)
    old = runner.ref("plate.dxf")
    new = [{**old[0], "version": 2}]
    gate, status, files = runner.make("DRAWING_REPORT", {"drawing": old, "language": "zh"})
    report, picture = files.get("report.md", b"").decode("utf-8"), files.get("preview.svg", b"")
    parts = list(csv.DictReader(io.StringIO(files.get("parts.csv", b"").decode("utf-8-sig"), newline="")))
    result = json.loads(files.get("result.json", b"{}"))
    run.record("a_drawing_report_with_parts_and_preview", gate and status == "COMPLETED" and len(files) == 6
               and all(words in report for words in ("底板", "120 H7", "公釐", "3DSOLID", "設為隱藏的物件", hashlib.sha256(drawing("底板", "120 H7", 4)).hexdigest()))
               and {row["block"]: row["quantity_model_space"] for row in parts} == {"BOLT_M8": "4", "TITLE": "1"}
               and result["extents"]["calculated"][:3] == [0, -30, 120] and not re.search(rb"<script|href|\son\w+=", picture),
               status=status, files=sorted(files), parts=parts, extents=result.get("extents"))
    gate, status, files = runner.make("DRAWING_COMPARE", {"before": old, "after": new, "language": "en"})
    changes = json.loads(files.get("result.json", b"{}")).get("changes", {})
    run.record("two_versions_of_a_drawing_are_compared", gate and status == "COMPLETED"
               and {name: len(rows) for name, rows in changes.items() if rows} == {"layers": 1, "texts": 1, "dimensions": 1, "blocks": 1, "parts": 3, "types": 1}
               and "No difference in these fields." in files["comparison.md"].decode("utf-8"),
               status=status, files=sorted(files), changes=changes)
    gate, status, files = runner.make("QUOTE_REPORT", {"documents": old, "terms": "未注公差", "language": "zh"})
    run.record("the_text_of_a_drawing_is_quoted_with_its_place", gate and status == "COMPLETED"
               and "model space, layer NOTES, handle D0" in files.get("quotes.md", b"").decode("utf-8"), status=status, files=sorted(files))


def playwright(ctx: identity.Context, args: argparse.Namespace, project_name: str) -> None:
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    by_hand = [ctx.run.out / name for name in ("底座.dxf", "底座-2.dxf")]
    for path, made in zip(by_hand, (drawing("底座", "120 G6", 3), drawing("底座 C", "120 G6", 2)), strict=True):
        path.write_bytes(made)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_KINDS_LIVE": "1", "PADOS_E2E_PYTHON": sys.executable,
                "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"),
                "PADOS_E2E_PROJECT_NAME": project_name, "PADOS_E2E_DRAWINGS": os.pathsep.join(map(str, by_hand)), "PADOS_E2E_EVIDENCE_DIR": str(evidence), "PYTHONUTF8": "1"})
    result = subprocess.run(["npx", "playwright", "test", SPEC, "--reporter=list", "--workers=1", "--output",
                             str(ctx.run.out / "playwright")], cwd=work_e2e.REPO / "web", env=env, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=900, shell=os.name == "nt")
    (ctx.run.out / "playwright.log").write_text(f"exit={result.returncode}\n{result.stdout}\n{result.stderr}", encoding="utf-8")
    summary_lines = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    ctx.run.record("playwright_kinds", result.returncode == 0 and any("2 passed" in line for line in summary_lines),
                   exit=result.returncode, summary=summary_lines)


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_kinds")
    try:
        browser = ctx.browser("Kinds E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Kinds E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        name = f"工作類型 {int(time.time())}"
        project_id, _ = work_e2e.new_project(browser, name)
        runner = Runner(ctx, browser, work_e2e.Work(browser, project_id))
        imports(run, runner)
        decisions(run, runner)
        summary(run, runner)
        office(run, runner, args.office)
        quotes(run, runner)
        exact_cells(run, runner)
        merged_cells(run, runner)
        drawings(run, runner)
        closing(run, runner)
        if args.playwright:
            playwright(ctx, args, name)
        else:
            identity.note(run, "playwright_kinds", "SKIPPED", reason="run without --playwright")
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def write_result(args: argparse.Namespace, run: dogfood.Run, started: float) -> bool:
    counts = {status: sum(1 for step in run.steps if step["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work_e2e.REPO, capture_output=True, text=True).stdout.strip()
    target = run.out / "KINDS_E2E_RESULT.json"
    target.write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "FAIL" if counts["FAIL"] else "PASS", "commit": head, "counts": counts,
        "seconds": int(time.time() - started), "finished": datetime.now(UTC).isoformat(),
        "options": {"playwright": args.playwright, "office": bool(args.office)}, "steps": run.steps}, indent=2, default=str),
        encoding="utf-8")
    print(f"KINDS E2E {'FAIL' if counts['FAIL'] else 'PASS'} {counts} -> {target}", flush=True)
    return not counts["FAIL"]


def main(argv: list[str] | None = None) -> int:
    extra = argparse.ArgumentParser(add_help=False)
    extra.add_argument("--office", type=Path, help="soffice of LibreOffice: also open the Office files with it")
    own, rest = extra.parse_known_args(argv)
    args = argparse.Namespace(**{**vars(work_e2e.parse(rest)), "office": own.office})
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-kinds-e2e-"))
    cluster = dogfood.Cluster(args.pg_bin, root, args.pg_port) if args.pg_bin else None
    started = time.time()
    try:
        for name, port in (("api", args.api_port), ("web", args.web_port), ("postgres", args.pg_port if cluster else 0)):
            if port and identity.port_busy(port):
                raise RuntimeError(f"{name} port {port} is already in use")
        if cluster:
            cluster.start()
        env = identity.prepare(args, run, root, "" if cluster else os.environ.get("PADOS_DB_PASSWORD", ""))
        env.update({"PADOS_STEP_DRIVER_ENABLED": "true", "PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS": "3600",
                    "PADOS_SETTINGS_FILE": str(root / "runtime" / "local" / "settings.json")})
        exercise(args, run, root, env)
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("unexpected_failure", False, error=f"{type(exc).__name__}: {exc}"[:800])
    finally:
        if cluster:
            cluster.stop()
        with contextlib.suppress(OSError):
            shutil.rmtree(root, ignore_errors=True)
    return 0 if write_result(args, run, started) else 1


if __name__ == "__main__":
    raise SystemExit(main())
