# SPDX-License-Identifier: AGPL-3.0-only
"""Live project knowledge E2E: real ``pados serve``, real PostgreSQL, real files, and with ``--playwright`` a real browser.

Reuses the shared bootstrap unchanged (``pados init``, a private loopback PostgreSQL, the lane migrations, browser
pairing). Every file is synthetic and written by this script. Then:

  1. the corpus database is put back to its previous revision: the page's status names the state and the command, that
     command is run, and the same server answers READY;
  2. two projects; every text format is imported with a paired session, found by search and opened as evidence with
     the anchor of its format; an image answers OCR_ENGINE_NOT_INSTALLED (live OCR is NOT validated here);
  3. the second project imports the same bytes: the first project's title, notes and ids stay unknown to it;
  4. a new version, the evidence of the old one, a proposal decided by the person, an idempotent reindex, a restart;
  5. a paired session may not remove a document; the control token may, after the preview, and only the last removal
     purges the stored content (checked in the database);
  6. with ``--tesseract`` the server gets that engine; a scan of three pages, the second one empty, is imported on the page;
  7. with ``--playwright``: web/e2e/knowledge-live.spec.ts does the main path in the browser.

Evidence: ``<out>/KNOWLEDGE_E2E_RESULT.json`` (``pados.knowledge-e2e.v1``). Exit 0 only when no step FAILED.
"""
from __future__ import annotations

import argparse
import contextlib
import http.client
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow_run  # noqa: E402 - shared helpers
import installation  # noqa: E402 - shared helpers
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)

REPO = dogfood.REPO
CONTRACT = "pados.knowledge-e2e.v1"
PREVIOUS_REVISION = "20260730_0011"
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
DOI = "10.5555/pados.synthetic.1"


def package(parts: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in parts.items():
            target.writestr(name, content)
    return buffer.getvalue()


def pdf(text: str) -> bytes:
    return pdf_of_pages([f"({text}) Tj"])


def long_pdf(pages: int = 400, lines: int = 250) -> bytes:
    """A text PDF of some megabytes. PADOS reads it for several seconds: long enough to cancel the import by hand."""
    return pdf_of_pages([" ".join(f"(Page {page} line {line} about the storage of seeds in a cold room.) Tj T*" for line in range(lines))
                         for page in range(1, pages + 1)])


def pdf_of_pages(texts: list[str]) -> bytes:
    """``texts``: what each page draws."""
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(texts)))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {len(texts)} >>".encode("ascii"),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for index, text in enumerate(texts):
        stream = f"BT /F1 12 Tf 72 720 Td 9 TL {text} ET".encode("ascii")
        objects += [b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                    b"/Resources << /Font << /F1 3 0 R >> >> >>" % (5 + 2 * index),
                    b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)]
    return pdf_file(objects)


def scanned_pdf(texts: list[str]) -> bytes:
    """A PDF as a scanner makes it: each page is a grey picture of 200 dpi and nothing else. An empty text is an empty sheet."""
    import pypdfium2

    kids = " ".join(f"{3 + 3 * index} 0 R" for index in range(len(texts)))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {len(texts)} >>".encode("ascii")]
    drawn = pypdfium2.PdfDocument(pdf_of_pages([f"/F1 24 Tf ({text}) Tj" for text in texts]))
    for index in range(len(texts)):
        picture, own = drawn[index].render(scale=200 / 72, grayscale=True), 3 + 3 * index
        wide, high, line, raw = picture.width, picture.height, picture.stride, bytes(picture.buffer)
        packed = zlib.compress(b"".join(raw[row * line:row * line + wide] for row in range(high)))
        draw = b"q 612 0 0 792 0 0 cm /Im Do Q"
        objects += [b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R /Resources << /XObject << /Im %d 0 R >> >> >>"
                    % (own + 1, own + 2), b"<< /Length %d >>\nstream\n%s\nendstream" % (len(draw), draw),
                    b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8 "
                    b"/Filter /FlateDecode /Length %d >>\nstream\n%s\nendstream" % (wide, high, len(packed), packed)]
    return pdf_file(objects)


def pdf_file(objects: list[bytes]) -> bytes:
    body, offsets = b"%PDF-1.4\n", []
    for number, content in enumerate(objects, start=1):
        offsets.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, content)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    size = len(objects) + 1
    return body + b"xref\n0 %d\n0000000000 65535 f \n" % size + table + (
        b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, len(body)))


def documents() -> dict[str, tuple[bytes, str, str]]:
    """name -> (bytes, a word only it contains, the anchor kind its evidence must have)."""
    return {
        "study.md": (f"# Synthetic study\n\nDOI: {DOI}\n\n## Method\n\nThe quokkafield method compares three "
                     "ways to store seeds.\n".encode(), "quokkafield", "lines"),
        "notes.txt": (b"First line.\nThe marmotline value was checked twice.\n", "marmotline", "lines"),
        "page.html": (f"<html><head><title>Page</title><script>fetch('http://127.0.0.1:1/')</script></head><body><h1>Survey"
                      f"</h1><p>The ibexparagraph cites https://doi.org/{DOI} as its source.</p></body></html>".encode(),
                      "ibexparagraph", "lines"),
        "report.docx": (package({"word/document.xml": f"<w:document {W}><w:body><w:p><w:r><w:t>The lynxblock paragraph."
                                                      "</w:t></w:r></w:p></w:body></w:document>"}), "lynxblock", "blocks"),
        "table.xlsx": (package({
            "xl/workbook.xml": f'<workbook {S} {R}><sheets><sheet name="Seeds" sheetId="1" r:id="rId1"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Type="t" '
                                          'Target="worksheets/sheet1.xml"/></Relationships>',
            "xl/worksheets/sheet1.xml": f'<worksheet {S}><sheetData><row r="2"><c r="B2" t="str"><v>otterscell</v></c>'
                                        '<c r="C2"><f>1+1</f><v>2</v></c></row></sheetData></worksheet>'}), "otterscell", "cells"),
        "data.csv": (b"name,value\nheronrow,4\n", "heronrow", "cells"),
        "config.json": (b'{"outer": {"inner": "badgerpath"}}', "badgerpath", "json"),
        "paper.pdf": (pdf("The falconpage sentence is on page one."), "falconpage", "page"),
    }


class Knowledge:
    """The knowledge routes of one project, called with a paired session (or the control token)."""

    def __init__(self, ctx: identity.Context, browser: identity.Browser, project: str) -> None:
        self.ctx, self.browser, self.base = ctx, browser, f"/control/projects/{project}/knowledge"

    def call(self, method: str, path: str = "", body: Any = None, *, operator: bool = False) -> tuple[int, Any]:
        if operator:
            return self.ctx.token_api.call(method, self.base + path, body)
        reply = self.browser.send(method, self.base + path, body)
        return reply.status, reply.body

    def upload(self, name: str, data: bytes, **options: str) -> tuple[int, Any]:
        headers = {**self.browser.headers("POST"), "Content-Type": "application/octet-stream"}
        connection = http.client.HTTPConnection("127.0.0.1", self.ctx.api_port, timeout=120)
        try:
            connection.request("POST", f"{self.base}/imports?{urlencode({'file_name': name, **options})}", data, headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read() or b"null")
        finally:
            connection.close()

    def finished(self, answer: tuple[int, Any]) -> dict[str, Any]:
        status, body = answer
        if status != 202:
            return {"status": "REFUSED", "error_code": (body.get("error") or {}).get("code"), "http": status}
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            job = self.call("GET", f"/jobs/{body['job']['id']}")[1]["job"]
            if job["status"] not in {"QUEUED", "RUNNING"}:
                return dict(job)
            time.sleep(0.3)
        return {"status": "TIMED_OUT", "error_code": None}

    def search(self, query: str) -> dict[str, Any]:
        return dict(self.call("POST", "/search", {"query": query})[1])


def not_configured_then_ready(ctx: identity.Context, knowledge: Knowledge, env: dict[str, str]) -> None:
    corpus = {**env, "PADOS_DB_NAME": dogfood.LANES["corpus"]}
    ctx.run.command("corpus_back_to_previous", [sys.executable, "-m", "alembic", "downgrade", PREVIOUS_REVISION], corpus)
    before = knowledge.call("GET")[1]["knowledge"]
    command = str(before["command"])
    config = ctx.root / "home" / "config" / "pados.env"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f"PADOS_DB_NAME={dogfood.LANES['operational']}\n", encoding="utf-8")  # the environment wins
    argv = [sys.executable, *command.split()[1:], "--home", str(ctx.root / "home")]
    done = ctx.run.command("status_command", argv, env, check=False)
    after = knowledge.call("GET")[1]["knowledge"]
    ctx.run.record("not_configured_names_the_command_that_fixes_it", before["state"] == "NOT_CONFIGURED"
                   and before["reason"] == "UPGRADE_AVAILABLE" and done.returncode == 0 and after["state"] == "READY",
                   before=before["reason"], command=command, exit=done.returncode, after=after["state"],
                   embedding=after["embedding"], ocr=after["ocr"], malware=after["malware_scanner"])


def formats(ctx: identity.Context, knowledge: Knowledge) -> dict[str, str]:
    ids: dict[str, str] = {}
    seen: dict[str, Any] = {}
    for name, (data, word, kind) in documents().items():
        job = knowledge.finished(knowledge.upload(name, data))
        hits = knowledge.search(word)["results"] if job["status"] == "SUCCEEDED" else []
        hit = next((item for item in hits if word in item["quote"]), {})
        evidence = knowledge.call("GET", f"/evidence/{hit['evidence_id']}")[1]["evidence"] if hit else {}
        ids[name] = str(job.get("document_id"))
        seen[name] = {"job": job["status"], "code": job["error_code"], "anchor": hit.get("anchor_label"),
                      "ok": bool(evidence) and hit["anchor"]["kind"] == kind and word in evidence["quote"]}
    ctx.run.record("every_text_format_is_searchable_with_its_anchor", all(item["ok"] for item in seen.values()), files=seen)
    mode = knowledge.search("quokkafield")
    state = knowledge.call("GET")[1]["knowledge"]["embedding"]["state"]
    expected = ("HYBRID", None) if state == "READY" else ("KEYWORD", state)  # the search and the page name the same reason
    ctx.run.record("search_mode_is_stated", (mode["mode"], mode["semantic_unavailable"]) == expected and mode["reranker"]["applied"] is False,
                   mode=mode["mode"], semantic_unavailable=mode["semantic_unavailable"], embedding=state)
    image = knowledge.finished(knowledge.upload("scan.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64))
    ctx.run.record("image_without_an_engine_is_refused_honestly", image["error_code"] == "OCR_ENGINE_NOT_INSTALLED"
                   and image["retryable"] is True, code=image["error_code"], live_ocr="NOT_LIVE_VALIDATED")
    broken = {name: knowledge.finished(knowledge.upload(name, data))["error_code"] for name, data in (
        ("broken.docx", b"PK\x03\x04broken"), ("tool.exe", b"MZ"), ("fake.txt", b"%PDF-1.4"), ("empty.md", b""))}
    ctx.run.record("bad_files_have_stable_codes", broken == {
        "broken.docx": "KNOWLEDGE_FILE_MALFORMED", "tool.exe": "KNOWLEDGE_FORMAT_UNSUPPORTED",
        "fake.txt": "KNOWLEDGE_CONTENT_MISMATCH", "empty.md": "KNOWLEDGE_FILE_EMPTY"}, codes=broken)
    return ids


def isolation(ctx: identity.Context, first: Knowledge, second: Knowledge, ids: dict[str, str]) -> str:
    private_title = "First project private title"
    first.call("POST", f"/documents/{ids['study.md']}/metadata", {"title": private_title, "tags": ["private"], "notes": "private note"})
    empty = second.search("quokkafield")
    data, word, _ = documents()["study.md"]
    job = second.finished(second.upload("mine.md", data))
    answers = [second.call("GET", "/documents")[1], second.search(word), second.call("GET", "/jobs")[1],
               second.call("GET", f"/documents/{job['document_id']}")[1]]
    text = json.dumps(answers, ensure_ascii=False)
    leaked = [value for value in (private_title, "private", "study.md", *ids.values()) if value in text]
    evidence = first.search(word)["results"][0]["evidence_id"]
    guessed = {path: second.call("GET", path)[0] for path in (
        f"/documents/{ids['notes.txt']}", f"/documents/{ids['study.md']}", f"/documents/{ids['notes.txt']}/removal-preview",
        f"/documents/{ids['notes.txt']}/units/1")}
    other = first.search("marmotline")["results"][0]["evidence_id"]
    guessed["evidence"] = second.call("GET", f"/evidence/{other}")[0]
    ctx.run.record("the_second_project_learns_nothing_about_the_first", empty["results"] == [] and not leaked
                   and job["outcome"] == "NEW_DOCUMENT" and set(guessed.values()) == {404} and bool(evidence),
                   outcome=job["outcome"], leaked=leaked, guessed_ids=sorted(set(guessed.values())))
    return str(job["document_id"])


def versions_and_relationships(ctx: identity.Context, knowledge: Knowledge, ids: dict[str, str]) -> None:
    old = knowledge.search("marmotline")["results"][0]["evidence_id"]
    job = knowledge.finished(knowledge.upload("notes-2.txt", b"The marmotsecond value replaced it.\n", document_id=ids["notes.txt"]))
    evidence = knowledge.call("GET", f"/evidence/{old}")[1]["evidence"]
    ctx.run.record("a_new_version_keeps_old_evidence", job["outcome"] == "NEW_VERSION" and "marmotline" in evidence["quote"]
                   and evidence["is_latest_version"] is False, outcome=job["outcome"], evidence_version=evidence["version"])
    created = knowledge.call("POST", "/relationships/proposals", {})[1]["created"]
    rows = knowledge.call("GET", "/relationships")[1]["relationships"]
    cites = next((row for row in rows if row["type"] == "CITES"), None)
    decided = knowledge.call("POST", f"/relationships/{cites['id']}/confirm", {})[1]["relationship"] if cites else {}
    ctx.run.record("a_citation_is_proposed_and_decided_by_a_person", bool(cites) and cites["status"] == "PROPOSED"
                   and bool(cites["evidence"]) and decided.get("status") == "CONFIRMED", created=created,
                   signal=cites and cites["signal"], decided_by=decided.get("decided_by"))
    again = knowledge.finished(knowledge.call("POST", "/reindex", {}))
    embedding = knowledge.call("GET")[1]["knowledge"]["embedding"]
    ready = embedding["state"] == "READY"  # without the model a reindex has nothing to do, and must say so
    ctx.run.record("reindex_finds_nothing_left_to_do", again["status"] == "SUCCEEDED" and again["outcome"] == ("REINDEXED" if ready else "KEYWORD_ONLY")
                   and again["progress"]["done"] == again["progress"]["total"] and embedding["index"]["passages"] > 0
                   and embedding["index"]["indexed"] == (embedding["index"]["passages"] if ready else 0),
                   outcome=again["outcome"], progress=again["progress"], embedding=embedding["state"], index=embedding["index"])


def stored(ctx: identity.Context, args: argparse.Namespace, digest: str) -> tuple[int, int]:
    with dogfood._connect(args.pg_host, args.pg_port, args.pg_user, "", dogfood.LANES["corpus"]) as connection:
        rows = [connection.execute(f"SELECT count(*) FROM {table} WHERE content_hash = %s", (digest,)).fetchone()[0]
                for table in ("corpus_document_versions", "corpus_purge_tombstones")]
    return int(rows[0]), int(rows[1])


def removal(ctx: identity.Context, args: argparse.Namespace, holders: list[tuple[Knowledge, str]]) -> None:
    knowledge, document = holders[0]
    digest = knowledge.call("GET", f"/documents/{document}")[1]["document"]["versions"][0]["content_hash"]
    preview = knowledge.call("GET", f"/documents/{document}/removal-preview")[1]["preview"]
    refused, body = knowledge.call("POST", f"/documents/{document}/remove",
                                   {"confirm": True, "confirmation": preview["confirmation"]})
    ctx.run.record("a_paired_session_may_not_remove", refused == 403 and body["error"]["code"] == "SESSION_SCOPE_DENIED",
                   http=refused)
    counts = []
    for holder, identity_ in holders:
        shown = holder.call("GET", f"/documents/{identity_}/removal-preview")[1]["preview"]
        status, _ = holder.call("POST", f"/documents/{identity_}/remove",
                                {"confirm": True, "confirmation": shown["confirmation"]}, operator=True)
        counts.append((status, *stored(ctx, args, digest)))
    ctx.run.record("only_the_last_removal_purges_the_content", counts == [(200, 1, 0), (200, 0, 1)],
                   http_versions_tombstones=counts)


def playwright_live(ctx: identity.Context, args: argparse.Namespace, project_name: str) -> None:
    run, evidence = ctx.run, args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    env = {key: value for key, value in os.environ.items() if not key.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_KNOWLEDGE_LIVE": "1", "PADOS_E2E_PROJECT_NAME": project_name, "PYTHONUTF8": "1",
                "PADOS_E2E_PYTHON": sys.executable, "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token"),
                "PADOS_E2E_EVIDENCE_DIR": str(evidence)})
    argv = ["npx", "playwright", "test", "e2e/knowledge-live.spec.ts", "--reporter=list", "--workers=1",
            "--output", str(run.out / "playwright-results")]
    result = subprocess.run(argv, cwd=REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=900, shell=os.name == "nt")
    (run.out / "playwright_knowledge_live.log").write_text(result.stdout + "\n--- stderr\n" + result.stderr, encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed|skipped)", line)]
    shots = sorted(path.name for path in evidence.glob("*.png"))
    run.record("playwright_knowledge_live", result.returncode == 0 and any("passed" in line for line in summary)
               and not any("failed" in line or "skipped" in line for line in summary) and bool(shots),
               exit=result.returncode, summary=summary, screenshots=shots)


def cancelled_by_hand(ctx: identity.Context, args: argparse.Namespace, knowledge: Knowledge, project_name: str) -> None:
    """A person cancels an import that runs, in a real browser, and imports the same file again."""
    path = ctx.root / "storage-plan.pdf"
    path.write_bytes(long_pdf())
    flow_run.page(args, ctx, "knowledge-cancel-live.spec.ts", "playwright_a_running_import_is_cancelled", PADOS_E2E_PROJECT_NAME=project_name,
                  PADOS_E2E_LONG_FILE=str(path))
    if not args.playwright:
        return
    documents = knowledge.call("GET", "/documents")[1]["documents"]
    titles, ids = [str(item["title"]) for item in documents], {item["id"] for item in documents if "storage-plan" in str(item["title"])}
    found = [hit for hit in knowledge.search("storage seeds cold room")["results"] if hit["document_id"] in ids]  # other documents name seeds, too
    ctx.run.record("after_the_cancelled_import_the_second_one_is_there_once", sum("storage-plan" in title for title in titles) == 1
                   and bool(found), titles=titles, hits=len(found))


def with_ocr(args: argparse.Namespace, env: dict[str, str]) -> dict[str, str]:
    """The settings of the guide "Scans and pictures", where the server of this run reads them: in its file, or its environment."""
    if not args.tesseract:
        return env
    said = subprocess.run([str(args.tesseract), "--version"], capture_output=True, text=True, timeout=60, check=True)
    values = {"PADOS_KNOWLEDGE_TESSERACT_PATH": args.tesseract.as_posix(), "PADOS_KNOWLEDGE_OCR_LANGUAGES": "eng",
              "PADOS_KNOWLEDGE_TESSERACT_VERSION": (said.stdout + said.stderr).split()[1].lstrip("v"),
              "PADOS_KNOWLEDGE_TESSDATA_DIR": (args.tesseract.parent / "tessdata").as_posix()}
    if dogfood.INSTALLED and dogfood.INSTALLED.home:
        installation.configure(dogfood.INSTALLED.home, values)
    return {**env, **values}


def scan_with_an_empty_page(ctx: identity.Context, args: argparse.Namespace, knowledge: Knowledge, project_name: str) -> None:
    """The scan is made for the test: no paper, but the real engine reads the pictures of its pages."""
    page_step, step = "playwright_a_scan_names_its_empty_page", "the_scan_is_found_by_its_text_and_names_the_empty_page"
    if not (args.tesseract and args.playwright):
        for name in (page_step, step):
            identity.note(ctx.run, name, "SKIPPED", reason="needs --tesseract and --playwright")
        return
    path = ctx.root / "seed-scan.pdf"
    path.write_bytes(scanned_pdf(["Reservoir pressure 4182 kPa", "", "Pelican storage notes"]))
    flow_run.page(args, ctx, "knowledge-scan-live.spec.ts", page_step, PADOS_E2E_PROJECT_NAME=project_name, PADOS_E2E_SCAN_FILE=str(path))
    jobs = [job for job in knowledge.call("GET", "/jobs")[1]["jobs"] if any("NO_TEXT_ON_PAGES" in item for item in job["warnings"])]
    anchors = [next((hit["anchor"] for hit in knowledge.search(word)["results"] if word in hit["quote"]), {}) for word in ("4182", "Pelican")]
    said = [[item for item in job["warnings"] if not item.startswith("EMBEDDING_UNAVAILABLE")] for job in jobs]  # no search by meaning here
    ctx.run.record(step, said == [["TEXT_FROM_OCR", "NO_TEXT_ON_PAGES:1:2"]]
                   and [(anchor.get("page"), anchor.get("source")) for anchor in anchors] == [(1, "ocr"), (3, "ocr")],
                   warnings=[job["warnings"] for job in jobs], anchors=anchors)


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    control_value = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control_value)
    ctx.remember("control", control_value)
    server = dogfood.start_server(run, env, args.api_port, "serve_knowledge")
    try:
        browser = ctx.browser("Knowledge E2E")
        paired = ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Knowledge E2E"))
        run.record("browser_paired", paired.status == 200 and bool(browser.csrf), http=paired.status)
        names = [f"知識庫示範 {letter} {int(time.time())}" for letter in "AB"]
        projects = [browser.send("POST", "/control/projects", {
            "name": name, "description": "", "idempotency_key": product.key("knowledge-project")}).body["project"]["id"]
            for name in names]
        first, second = (Knowledge(ctx, browser, project) for project in projects)
        if dogfood.INSTALLED and dogfood.INSTALLED.shared:
            identity.note(run, "not_configured_names_the_command_that_fixes_it", "SKIPPED", reason="it would downgrade the shared database")
        else:
            not_configured_then_ready(ctx, first, env)
        ids = formats(ctx, first)
        shared = isolation(ctx, first, second, ids)
        versions_and_relationships(ctx, first, ids)
        before = [(hit["evidence_id"], hit["quote"]) for hit in first.search("falconpage")["results"]]
        dogfood.stop_server(server)
        env = with_ocr(args, env)
        server = dogfood.start_server(run, env, args.api_port, "serve_knowledge_again")
        after = [(hit["evidence_id"], hit["quote"]) for hit in first.search("falconpage")["results"]]
        run.record("knowledge_survives_a_restart", len(before) == 1 and "falconpage" in before[0][1] and after == before, before=before, after=after)
        removal(ctx, args, [(first, ids["study.md"]), (second, shared)])
        if args.playwright:
            playwright_live(ctx, args, names[1])
        else:
            identity.note(run, "playwright_knowledge_live", "SKIPPED", reason="run without --playwright")
        scan_with_an_empty_page(ctx, args, second, names[1])
        cancelled_by_hand(ctx, args, second, names[1])
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, help="screenshot directory for --playwright (default: <out>/shots)")
    parser.add_argument("--pg-bin", type=Path, required=True, help="native PostgreSQL bin dir (with pgvector)")
    parser.add_argument("--pg-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--api-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--web-port", type=int, default=0, help="0: a free port")
    parser.add_argument("--tesseract", type=Path, help="an installed Tesseract with English beside it, for the scan with an empty page")
    parser.add_argument("--playwright", action="store_true", help="also run web/e2e/knowledge-live.spec.ts")
    args = parser.parse_args(argv)
    args.pg_host, args.pg_user = "127.0.0.1", "pados"
    for name in ("pg_port", "api_port", "web_port"):
        setattr(args, name, getattr(args, name) or identity.free_port())
    run = dogfood.Run(args.out.resolve())
    args.evidence = args.evidence or run.out / "shots"
    root = Path(tempfile.mkdtemp(prefix="pados-knowledge-e2e-"))
    cluster, started = dogfood.Cluster(args.pg_bin, root, args.pg_port), time.time()
    try:
        cluster.start()
        env = identity.prepare(args, run, root, "")
        env["PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS"] = "3600"
        exercise(args, run, root, env)
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("unexpected_failure", False, error=f"{type(exc).__name__}: {exc}"[:800])
    finally:
        cluster.stop()
        with contextlib.suppress(OSError):
            shutil.rmtree(root, ignore_errors=True)
    passed = not any(step["status"] == "FAIL" for step in run.steps)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    counts = {status: sum(1 for step in run.steps if step["status"] == status) for status in ("PASS", "FAIL", "SKIPPED")}
    target = run.out / "KNOWLEDGE_E2E_RESULT.json"
    target.write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": head,
        "platform": platform.platform(), "python": sys.version.split()[0], "seconds": int(time.time() - started),
        "finished": datetime.now(UTC).isoformat(), "counts": counts, "live_ocr": "A_SCAN_MADE_FOR_THE_TEST" if args.tesseract else "NOT_LIVE_VALIDATED",
        "options": {"playwright": args.playwright}, "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    print(f"KNOWLEDGE E2E {'PASS' if passed else 'FAIL'} {counts} -> {target}", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
