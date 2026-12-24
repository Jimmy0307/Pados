# SPDX-License-Identifier: AGPL-3.0-only
"""Live run of a document collection: a folder of more than 200 synthetic files, imported twice with changes in between.

Real ``pados serve``, real PostgreSQL, a real browser (web/e2e/library-live.spec.ts). Every file is written by this script.

  1. browser: keep original files, choose the folder, read the comparison, lose the connection during the import, go on;
  2. here: change, add, rename and delete files on disk; name one old version in a relationship;
  3. browser: choose the folder again, import only the changes, open a quotation at its place in the kept PDF, remove the old
     versions nothing names, give a document without a project to this one, search memories;
  4. here: the same folder at the terminal (``pados knowledge import-folder``), the project map in the notes, the counts in
     the database, a restart.

Simulated: the document without a project is made by deleting the project entry of an imported one, because no current
version can create it. ``--model-root`` uses an installed embedding model; without it, search is by words.
Evidence: ``<out>/LIBRARY_E2E_RESULT.json``. Exit 0 only when no step FAILED.
"""
from __future__ import annotations

import argparse
import contextlib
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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import identity_e2e as identity  # noqa: E402 - shared helpers (unchanged)
import knowledge_e2e as base  # noqa: E402 - shared helpers (unchanged)
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers (unchanged)
import product_flow_e2e as product  # noqa: E402 - shared helpers (unchanged)

REPO = Path(__file__).resolve().parents[2]
CONTRACT = "pados.library-e2e.v1"
NOTES, TABLES, PAPERS, PAGES = 185, 12, 8, 5
IMPORTED = NOTES + TABLES + PAPERS + PAGES
CHANGED_NOTES, ADDED = 12, 5
MEMORIES = (("Backups", "The database is saved to a second disk every Sunday evening."),
            ("Colours", "Charts use blue for measured values and grey for estimates."),
            ("Meetings", "The weekly meeting starts at nine o'clock on Tuesday."))


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def build_folder(root: Path) -> None:
    for number in range(NOTES):
        _write(root / f"notes/{number // 50}/note-{number:03}.md", (
            f"# Observation {number}\n\n## Result\n\nPlot sprout{number:03} grew {number % 17 + 3} centimetres in week one.\n").encode())
    for number in range(TABLES):
        _write(root / f"tables/table-{number:02}.csv", f"plot,height\ngrid{number:02},{number + 4}\n".encode())
    for number in range(PAPERS):
        _write(root / f"papers/paper-{number}.pdf", base.pdf(f"The heronpage{number} sentence is the finding of this paper."))
    for number in range(PAGES):
        _write(root / f"pages/page-{number}.html", f"<html><body><h1>Page</h1><p>The otterweb{number} text.</p></body></html>".encode())
    _write(root / "copy-of-note-100.md", (root / "notes/2/note-100.md").read_bytes())
    _write(root / "tool.exe", b"MZ")
    _write(root / "empty.md", b"")
    _write(root / ".private/hidden.md", b"never read\n")


def change_folder(root: Path) -> None:
    for number in range(CHANGED_NOTES):
        path = root / f"notes/0/note-{number:03}.md"
        path.write_bytes(path.read_bytes() + f"\nCorrected after a second look: fixedvalue{number:03}.\n".encode())
    _write(root / "papers/paper-0.pdf", base.pdf("The heronpage0 finding was corrected in the second edition."))
    for number in range(ADDED):
        _write(root / f"notes/new/later-{number}.md", f"# Later {number}\n\nThe lateword{number} was added.\n".encode())
    (root / "archive").mkdir()
    (root / "notes/3/note-150.md").rename(root / "archive/note-150.md")
    for number in (160, 161, 162):
        (root / f"notes/3/note-{number}.md").unlink()


def playwright(ctx: identity.Context, args: argparse.Namespace, project: str, folder: Path, phase: str) -> None:
    run, evidence = ctx.run, run_evidence(ctx)
    env = {key: value for key, value in os.environ.items() if not key.startswith("PADOS_")}
    env.update({"PADOS_WEB_PORT": str(args.web_port), "PADOS_WEB_BACKEND_URL": f"http://127.0.0.1:{ctx.api_port}",
                "PADOS_E2E_LIBRARY_PHASE": phase, "PADOS_E2E_PROJECT_NAME": project, "PADOS_E2E_FOLDER": str(folder),
                "PADOS_E2E_MEANING": "1" if args.model_root else "0", "PYTHONUTF8": "1", "PADOS_E2E_PYTHON": sys.executable,
                "PADOS_E2E_API_URL": f"http://127.0.0.1:{ctx.api_port}", "PADOS_E2E_EVIDENCE_DIR": str(evidence),
                "PADOS_E2E_TOKEN_FILE": str(ctx.root / "runtime" / "local" / "control.token")})
    argv = ["npx", "playwright", "test", "e2e/library-live.spec.ts", "--reporter=list", "--workers=1",
            "--output", str(run.out / f"playwright-{phase}")]
    started = time.monotonic()
    result = subprocess.run(argv, cwd=REPO / "web", env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=3600, shell=os.name == "nt")
    (run.out / f"playwright_{phase}.log").write_text(result.stdout + "\n--- stderr\n" + result.stderr, encoding="utf-8")
    summary = [line.strip() for line in result.stdout.splitlines() if re.search(r"\d+ (passed|failed)", line)]
    run.record(f"browser_{phase}", result.returncode == 0 and any("passed" in line for line in summary), summary=summary,
               seconds=int(time.monotonic() - started))


def run_evidence(ctx: identity.Context) -> Path:
    folder = ctx.run.out / "shots"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def corpus(args: argparse.Namespace, sql: str, values: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    with dogfood._connect(args.pg_host, args.pg_port, args.pg_user, "", dogfood.LANES["corpus"]) as connection:
        cursor = connection.execute(sql, values)
        return cursor.fetchall() if cursor.description else []


def stored(args: argparse.Namespace, project: str) -> dict[str, int]:
    names = {"documents": "corpus_project_documents", "versions": "corpus_project_document_versions",
             "originals": "corpus_project_originals"}
    return {name: int(corpus(args, f"SELECT count(*) FROM {table} WHERE project_id = %s", (project,))[0][0])
            for name, table in names.items()}


def without_project(args: argparse.Namespace, knowledge: base.Knowledge) -> None:
    job = knowledge.finished(knowledge.upload("early.pdf", base.pdf("The badgerearly sentence comes from an early installation.")))
    document = corpus(args, "SELECT document_id FROM corpus_project_documents WHERE id = %s", (job["document_id"],))[0][0]
    corpus(args, "DELETE FROM corpus_project_documents WHERE id = %s", (job["document_id"],))
    corpus(args, "UPDATE corpus_documents SET project_id = NULL, canonical_title = 'early paper' WHERE id = %s", (document,))
    corpus(args, "UPDATE corpus_document_versions SET source_path = 'old/early.pdf' WHERE document_id = %s", (document,))


def name_an_old_version(ctx: identity.Context, knowledge: base.Knowledge) -> None:
    hits = [knowledge.search(word)["results"][0] for word in ("sprout000", "sprout020")]
    status, _ = knowledge.call("POST", "/relationships", {
        "left_document_id": hits[0]["document_id"], "right_document_id": hits[1]["document_id"], "type": "SUPPORTS",
        "evidence_ids": [hits[0]["evidence_id"]]})
    ctx.run.record("one_old_version_is_named_by_a_relationship", status == 201, http=status)


def memories(ctx: identity.Context, project: str) -> None:
    url = f"/control/projects/{project}/memory"
    for title, words in MEMORIES:
        made = ctx.token_api.call("POST", f"{url}/notes", {"title": title, "text": words,
                                                          "idempotency_key": product.key("library-memory")})[1]
        ctx.token_api.call("POST", f"{url}/{made['memory_id']}/confirm", {"version": 1})
    confirmed = ctx.token_api.call("GET", f"{url}")[1]
    ctx.run.record("memories_are_confirmed", confirmed["total"] == len(MEMORIES), total=confirmed["total"])


def terminal(ctx: identity.Context, env: dict[str, str], project: str, folder: Path) -> None:
    (folder / "notes/0/note-020.md").write_text("# Observation 20\n\nChanged for the terminal: terminalword.\n", encoding="utf-8")
    done = ctx.run.command("import_folder_at_the_terminal", [
        sys.executable, "-m", "pados.cli.main", "knowledge", "import-folder", str(folder), "--project", project, "--yes",
        "--json"], env, check=False)
    answer = json.loads(done.stdout[done.stdout.index("{"):]) if "{" in done.stdout else {}
    counts = answer.get("plan", {}).get("counts", {})
    ctx.run.record("the_terminal_knows_the_folder_of_the_page", done.returncode == 0 and counts.get("NEW") == 0
                   and [item["path"] for item in answer["results"]] == ["notes/0/note-020.md"], exit=done.returncode, counts=counts)


def project_map(ctx: identity.Context, browser: identity.Browser, project: str) -> None:
    import http.client
    connection = http.client.HTTPConnection("127.0.0.1", ctx.api_port, timeout=60)
    connection.request("GET", f"/control/projects/{project}/vault/archive", headers=browser.headers("GET"))
    data = connection.getresponse().read()
    connection.close()
    with zipfile.ZipFile(io.BytesIO(data)) as notes:
        names = set(notes.namelist())
        name = next((item for item in names if item.endswith(".canvas")), None)
        canvas = json.loads(notes.read(name)) if name else {"nodes": [], "edges": []}
    ids = {node["id"] for node in canvas["nodes"]}
    files = [node["file"] for node in canvas["nodes"] if node["type"] == "file"]
    missing = [item for item in files if not any(path.endswith(item) or item.endswith(path) for path in names)]
    joined = all(edge["fromNode"] in ids and edge["toNode"] in ids for edge in canvas["edges"])
    ctx.run.record("the_notes_hold_a_project_map", bool(files) and joined and not missing, canvas=name, nodes=len(ids),
                   edges=len(canvas["edges"]), missing=missing[:5])


def exercise(args: argparse.Namespace, run: dogfood.Run, root: Path, env: dict[str, str]) -> None:
    control = (root / "runtime" / "local" / "control.token").read_text(encoding="utf-8").strip()
    ctx = identity.Context(run, env, root, identity.Http(args.api_port), args.api_port,
                           f"http://127.0.0.1:{args.web_port}", control)
    ctx.remember("control", control)
    folder = root / "Papers"
    build_folder(folder)
    server = dogfood.start_server(run, env, args.api_port, "serve_library")
    try:
        browser = ctx.browser("Library E2E")
        ctx.pair(browser, ctx.mint_code("device_pair_cli_json", "Library E2E"))
        name = f"資料夾示範 {int(time.time())}"
        project = browser.send("POST", "/control/projects", {
            "name": name, "description": "", "idempotency_key": product.key("library-project")}).body["project"]["id"]
        knowledge = base.Knowledge(ctx, browser, project)
        without_project(args, knowledge)
        memories(ctx, project)
        playwright(ctx, args, name, folder, "first")
        first = stored(args, project)
        run.record("every_file_is_stored_once_with_its_original", first == {
            "documents": IMPORTED, "versions": IMPORTED, "originals": IMPORTED}, stored=first, expected=IMPORTED)
        name_an_old_version(ctx, knowledge)
        change_folder(folder)
        playwright(ctx, args, name, folder, "second")
        second = stored(args, project)  # one unlinked document came in; of 13 old versions only the named one stays
        run.record("only_the_changes_were_added_and_old_versions_cleaned", second == {
            "documents": IMPORTED + ADDED + 1, "versions": IMPORTED + ADDED + 1 + 1, "originals": IMPORTED + ADDED + 1},
            stored=second)
        run.record("a_quotation_of_the_removed_edition_is_gone", not [
            hit for hit in knowledge.search("heronpage0")["results"] if "sentence is the finding" in hit["quote"]
            and "heronpage0" in hit["quote"]])
        terminal(ctx, env, project, folder)
        project_map(ctx, browser, project)
        usage = ctx.token_api.call("GET", "/control/operations/storage")[1]
        size = corpus(args, "SELECT coalesce(sum(size_bytes), 0) FROM corpus_originals")[0][0]
        run.record("the_storage_page_counts_the_original_files", f'"original_bytes": {int(size)}' in json.dumps(usage), bytes=int(size))
        dogfood.stop_server(server)
        server = dogfood.start_server(run, env, args.api_port, "serve_library_again")
        run.record("the_collection_survives_a_restart", bool(knowledge.search("terminalword")["results"]))
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True, help="native PostgreSQL bin dir (with pgvector)")
    parser.add_argument("--model-root", type=Path, help="PADOS_MODEL_ROOT with the installed embedding model")
    args = parser.parse_args(argv)
    args.pg_host, args.pg_user = "127.0.0.1", "pados"
    for name in ("pg_port", "api_port", "web_port"):
        setattr(args, name, identity.free_port())
    run = dogfood.Run(args.out.resolve())
    root = Path(tempfile.mkdtemp(prefix="pados-library-e2e-"))
    cluster, started = dogfood.Cluster(args.pg_bin, root, args.pg_port), time.time()
    try:
        cluster.start()
        env = identity.prepare(args, run, root, "")
        env["PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS"] = "7200"
        env["PADOS_MODEL_ROOT"] = str(args.model_root.resolve() if args.model_root else root / "no-models")
        exercise(args, run, root, env)
    except Exception as exc:  # noqa: BLE001 - every failure is recorded as evidence, then the run fails
        run.record("unexpected_failure", False, error=f"{type(exc).__name__}: {exc}"[:800])
    finally:
        cluster.stop()
        with contextlib.suppress(OSError):
            shutil.rmtree(root, ignore_errors=True)
    passed = not any(step["status"] == "FAIL" for step in run.steps)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    target = run.out / "LIBRARY_E2E_RESULT.json"
    target.write_text(json.dumps({
        "runner_contract": CONTRACT, "verdict": "PASS" if passed else "FAIL", "commit": head,
        "platform": platform.platform(), "python": sys.version.split()[0], "seconds": int(time.time() - started),
        "finished": datetime.now(UTC).isoformat(), "files": IMPORTED, "embedding_model": bool(args.model_root),
        "simulated": ["document without a project"], "steps": run.steps}, indent=2, default=str), encoding="utf-8")
    print(f"LIBRARY E2E {'PASS' if passed else 'FAIL'} -> {target}", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
