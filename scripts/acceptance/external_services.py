# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance of services and programs: a gateway or paid model API, ClamAV, and search over private documents."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from external_evidence import ROOT, Check, Context, Finding, NotConfigured, Refused, check, server_version
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from pados.compute_node.gateway_contract import ContractError, load_gateway_contract
from pados.enterprise.classification import DataClassification
from pados.external_integrations.checks import closed_code, scanner_settings, speaks_openai
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.formats import format_of
from pados.project_knowledge.indexing import LocalEmbedder
from pados.providers.setup import GATEWAY_KIND
from pados.remote.scanner import SCAN_TIMEOUT_SECONDS, build_scanner
from pados.remote.staging import StagingError


# --- gateway and paid model API -----------------------------------------------------------------------------------
def _ready_connection(view: Mapping[str, Any], *, openai: bool) -> str:
    """The address of a connection that can be tested now."""
    if view.get("kind") != GATEWAY_KIND:
        raise NotConfigured("CONNECTION_IS_NOT_A_GATEWAY_CONTRACT")
    gateway = view["gateway"]
    if gateway.get("contract") != "OK":
        raise Refused(closed_code(ValueError(gateway.get("code")), "GATEWAY_CONTRACT_INVALID"))
    if openai:
        try:
            contract = load_gateway_contract(view["settings"]["contract_path"])
        except ContractError as error:
            raise Refused(closed_code(error, "GATEWAY_CONTRACT_INVALID")) from None
        if not speaks_openai(contract):
            raise NotConfigured("CONTRACT_IS_NOT_IN_THE_OPENAI_CHAT_FORMAT")
    missing = [code for code, there in (
        ("CONNECTION_IS_OFF", view.get("enabled")),
        (f"ENVIRONMENT_VARIABLE_NOT_SET:{gateway.get('auth_env')}", gateway.get("auth_env_present") is not False),
        ("CHAT_NOT_ENABLED_IN_CONTRACT", gateway.get("contract_execution_enabled"))) if not there]
    if missing:
        raise NotConfigured(*missing)
    return str(gateway["base_url"])


def connection(context: Context, *, provider_id: str, model: str | None, openai: bool) -> Finding:
    """PADOS itself calls the service, through the same probe as the Models & connections page."""
    path = f"/control/providers/{provider_id}"
    try:
        view = context.call("GET", path)["provider"]
    except Refused as error:
        if error.code == "PROVIDER_NOT_CONFIGURED":
            raise NotConfigured("CONNECTION_MISSING") from None
        raise
    base_url = _ready_connection(view, openai=openai)
    version = server_version(context)
    context.say("PADOS now sends one fixed, public test sentence to the service. A paid service may charge for it.")
    body: dict[str, Any] = {"probe_chat": True, **({"model": model} if model else {})}
    found = {row["check"]: row for row in context.call("POST", f"{path}/diagnostics", body)["provider"]["checks"]}
    checks = [version]
    for name in ("contract", "health", "discovery", "probe_chat"):
        row = found.get(name, {})
        checks.append(check(name, row.get("status") == "PASS", str(row.get("code") or "CHECK_DID_NOT_RUN")))
    return Finding(tuple(checks), context.stand_ins([base_url]), {"provider": provider_id, "base_url": base_url}, limits=(
        "One health check, one model list and one short question. Load, limits, cost and the quality of answers were not "
        "tested.", "PADOS cannot see who runs the server behind the address."))


# --- ClamAV -------------------------------------------------------------------------------------------------------
_VERSION = re.compile(r"ClamAV \d{1,3}\.\d{1,3}[0-9A-Za-z./: _-]{0,80}")
STAND_IN_SCANNER: Final = "STAND_IN_PROGRAM_IS_NOT_CLAMAV"
CLEAN_TEXT: Final = b"PADOS acceptance: this text is clean.\n"


def eicar() -> bytes:
    """The standard harmless test text that every scanner reports. Built here, so that no file contains it."""
    return "".join((r"X5O!P%@AP[4\PZX54(P^)", "7CC)7}$EI", "CAR-STANDARD-ANTI", "VIRUS-TEST-FILE!$H+H*")).encode("ascii")


def _clamav_version(setting: str) -> str | None:
    program = setting.partition(":")[2]
    try:
        done = subprocess.run([program, "--version"], capture_output=True, timeout=SCAN_TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = _VERSION.match((done.stdout or b"").decode("ascii", "replace"))
    return found.group(0).strip() if found else None


def _scan(name: str, scan: Callable[[bytes], bool], content: bytes, *, clean: bool) -> Check:
    try:
        verdict = scan(content)
    except StagingError as error:
        return Check(name, "FAIL", error.code)
    return check(name, verdict is clean, "CLEAN_TEXT_REPORTED_AS_INFECTED" if clean else "TEST_TEXT_NOT_DETECTED")


def clamav(context: Context) -> Finding:
    """Every configured scanner reads one clean text and the standard test text."""
    try:
        uses = {use: setting for use, setting in scanner_settings(context.settings).items() if setting}
        scanners = {setting: build_scanner(setting) for setting in uses.values()}
    except ValueError as error:
        raise Refused(closed_code(error, "REMOTE_CONFIG_UNREADABLE")) from None
    if not uses:
        raise NotConfigured("SETTING_NOT_SET:PADOS_KNOWLEDGE_MALWARE_SCANNER")
    checks: list[Check] = []
    found: list[str | None] = []
    for setting, scan in scanners.items():
        assert scan is not None  # only a missing setting gives no scanner
        used_by = "+".join(use for use, value in uses.items() if value == setting)
        checks += [_scan(f"clean_text_is_clean:{used_by}", scan, CLEAN_TEXT, clean=True),
                   _scan(f"test_text_is_detected:{used_by}", scan, eicar(), clean=False)]
        found.append(_clamav_version(setting))
    doubles = (STAND_IN_SCANNER,) if None in found else ()
    return Finding(tuple(checks), doubles, {"uses": sorted(uses), "versions": found}, limits=(
        "The standard test text shows that the scanner is connected and reports a finding. It does not show how many "
        "real threats the scanner knows. The version line is what the program says about itself.",))


# --- private documents --------------------------------------------------------------------------------------------
MIN_QUESTIONS: Final = 10
STAND_IN_DOCUMENTS: Final = "STAND_IN_DOCUMENTS_OF_THIS_REPOSITORY"
_LEVEL: Final = DataClassification.CONFIDENTIAL


@dataclass(frozen=True)
class Questions:
    asked: dict[str, tuple[str, ...]]
    unanswerable: tuple[str, ...]


def _texts(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item.strip() for item in value):
        raise ValueError("QUESTIONS_FILE_INVALID")
    return tuple(value)


def read_questions(path: Path, names: frozenset[str]) -> Questions:
    """``{"questions": [{"question", "expected": [file names]}], "unanswerable": [...]}``; every file must exist."""
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        rows = [(str(row["question"]).strip(), _texts(row["expected"])) for row in document["questions"]]
        unanswerable = _texts(document["unanswerable"])
    except (OSError, ValueError, KeyError, TypeError):
        raise NotConfigured("QUESTIONS_FILE_INVALID") from None
    if len(rows) < MIN_QUESTIONS or len(dict(rows)) != len(rows) or not all(question for question, _ in rows):
        raise NotConfigured(f"QUESTIONS_FILE_NEEDS_{MIN_QUESTIONS}_DIFFERENT_QUESTIONS")
    if any(name not in names for _, expected in rows for name in expected):
        raise NotConfigured("EXPECTED_FILE_NOT_IN_FOLDER")
    return Questions(dict(rows), unanswerable)


def read_documents(folder: Path) -> tuple[dict[str, bytes], dict[str, str], int]:
    """The files PADOS accepts, the first name of every file (equal files are one document), and how many it skipped."""
    if not folder.is_dir():
        raise NotConfigured("FOLDER_NOT_FOUND")
    documents: dict[str, bytes] = {}
    first: dict[str, str] = {}
    by_digest: dict[str, str] = {}
    skipped = 0
    for path in sorted(item for item in folder.rglob("*") if item.is_file()):
        name = path.relative_to(folder).as_posix()
        try:
            format_of(name)
            data = path.read_bytes()
        except (KnowledgeError, OSError):
            skipped += 1
            continue
        first[name] = by_digest.setdefault(hashlib.sha256(data).hexdigest(), name)
        if first[name] == name:
            documents[name] = data
    if not documents:
        raise NotConfigured("FOLDER_HAS_NO_ACCEPTED_DOCUMENT")
    return documents, first, skipped


def require_benchmark_database(url: str) -> None:
    try:
        parsed = make_url(url)
    except (ValueError, SQLAlchemyError):
        raise NotConfigured("DATABASE_URL_INVALID") from None
    if parsed.host not in {"127.0.0.1", "localhost", "::1"} or not str(parsed.database).startswith("pados_bench_"):
        raise NotConfigured("BENCHMARK_NEEDS_A_LOCAL_DATABASE_NAMED_pados_bench_")


def _measure(url: str, documents: dict[str, bytes], questions: Questions) -> dict[str, Any]:
    from scripts.benchmarks import knowledge_retrieval_benchmark as benchmark

    engine = create_engine(url)
    try:
        with tempfile.TemporaryDirectory(prefix="pados-acceptance-") as staging:
            project, names, seconds = benchmark.load(engine, Path(staging), documents, _LEVEL)
        found = benchmark.measure(engine, project, names, asked=questions.asked, unanswerable=questions.unanswerable,
                                  level=_LEVEL)
    except (SystemExit, KnowledgeError):  # its text can name the document
        raise Refused("A_DOCUMENT_COULD_NOT_BE_IMPORTED") from None
    except SQLAlchemyError:
        raise Refused("BENCHMARK_DATABASE_UNAVAILABLE") from None
    finally:
        engine.dispose()
    return {"rankings": found["rankings"], "similarity": found["similarity"],
            "search_ms_median": found["search_ms_median"], "import_seconds": round(seconds, 1)}


MIN_SUCCESS = 0.8  # a run may ask for more, never for less


def corpus(context: Context, *, folder: Path, questions_file: Path, database_url: str, min_success: float) -> Finding:
    if not MIN_SUCCESS <= min_success <= 1:
        raise NotConfigured("MIN_SUCCESS_BELOW_0.8")
    require_benchmark_database(database_url)
    if reason := LocalEmbedder(enabled=context.settings.knowledge_embedding_enabled).unavailable():
        raise NotConfigured(f"LOCAL_MODEL_NOT_USABLE:{reason}")
    documents, first, skipped = read_documents(folder)
    questions = read_questions(questions_file, frozenset(first))
    asked = {question: tuple(first[name] for name in names) for question, names in questions.asked.items()}
    context.say(f"Reading {len(documents)} documents on this computer. Nothing is sent anywhere.\n"
                "Delete the benchmark database afterwards: it holds the text of your documents.")
    measured = _measure(database_url, documents, Questions(asked, questions.unanswerable))
    success = measured["rankings"]["hybrid"]["success_at_5"]
    public = folder.resolve().is_relative_to(ROOT)
    return Finding((check("expected_document_in_the_first_five", success >= min_success, "TOO_MANY_DOCUMENTS_NOT_FOUND",
                          required=min_success, **measured),),
                   (STAND_IN_DOCUMENTS,) if public else (),
                   {"documents": len(documents), "files_skipped": skipped, "questions": len(asked)}, limits=(
        "The numbers are true for these documents and questions only. The person chose both.",))
