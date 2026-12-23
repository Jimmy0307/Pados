# SPDX-License-Identifier: AGPL-3.0-only
"""An 8D report from facts a person enters, one row for each fact, through the grounding pipeline of this pack.

Nothing is invented: a discipline without a recorded fact stays open in the report and the outcome is not COMPLETE.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from pados.packs.problem_solving.contracts import (
    EIGHT_D,
    Claim,
    ClaimSet,
    EvidenceItem,
    EvidenceKind,
    EvidencePack,
    ProblemSolvingReport,
    ReportStatus,
    SectionStatus,
)
from pados.packs.problem_solving.pipeline import build_report, verify_report
from pados.work_kinds.contract import (
    Choice,
    Column,
    Document,
    FieldKind,
    InputField,
    Label,
    Outcome,
    OutputFile,
    Runs,
    ToolInput,
    ToolRefused,
    ToolResult,
    WorkKind,
)

_CASE, _RECORDED = "case.1", "recorded"
_TITLES = MappingProxyType({
    "D1": Label("小組", "Team"), "D2": Label("問題描述", "Problem description"),
    "D3": Label("臨時圍堵措施", "Containment actions"), "D4": Label("根本原因", "Root cause"),
    "D5": Label("永久矯正措施", "Permanent corrective actions"),
    "D6": Label("實施與驗證", "Implementation and validation"),
    "D7": Label("預防再發", "Prevention of recurrence"), "D8": Label("結案與表揚", "Closure and recognition")})
_KINDS = MappingProxyType({
    "OBSERVATION": Label("觀察", "Observation"), "MEASUREMENT": Label("量測", "Measurement"),
    "DOCUMENT": Label("文件", "Document"), "INTERVIEW": Label("訪談", "Interview"),
    "TEST_RESULT": Label("測試結果", "Test result")})
_WORDS = MappingProxyType({
    "zh": MappingProxyType({"open": "（尚無記錄的事實，待補）", "source": "來源", "files": "佐證文件", "status": "狀態",
                            "note": "每一點都是填寫者記錄的事實；PADOS 沒有補寫或推論任何內容。"}),
    "en": MappingProxyType({"open": "(no fact recorded yet; still open)", "source": "source", "files": "Supporting "
                            "documents", "status": "Status", "note": "Every point is a fact entered by a person; PADOS "
                            "added and inferred nothing."})})
_OUTCOMES = MappingProxyType({ReportStatus.COMPLETE: Outcome.COMPLETE, ReportStatus.INCOMPLETE: Outcome.PARTIAL})


def _facts(rows: Sequence[Mapping[str, str]]) -> tuple[EvidencePack, ClaimSet]:
    items: list[EvidenceItem] = []
    claims: list[Claim] = []
    subjects = {section.section_id: section.subjects[0] for section in EIGHT_D.sections}
    for number, row in enumerate(rows, start=1):
        statement = " ".join(row["fact"].split())
        source = " ".join(row["source"].split())
        digest = hashlib.sha256(f"{number}\n{statement}\n{source}".encode()).hexdigest()
        subject = subjects[row["section"]]
        items.append(EvidenceItem(evidence_id=f"fact.{number}", case_id=_CASE, source_id="person.entry",
                                  kind=EvidenceKind(row["kind"]), content_digest=digest, statement=statement,
                                  subject=subject, assertion=_RECORDED))
        claims.append(Claim(claim_id=f"claim.{number}", case_ids=(_CASE,), section=row["section"], subject=subject,
                            assertion=_RECORDED, text=statement, citations=(f"fact.{number}",)))
    return EvidencePack(cases=(_CASE,), items=tuple(items)), ClaimSet(claims=tuple(claims))


def _escaped(value: str) -> str:
    return "".join(f"\\{ch}" if ch in "\\`*_[]<>#|" else ch for ch in " ".join(value.split()))


def _render(given: ToolInput, rows: Sequence[Mapping[str, str]], report: ProblemSolvingReport,
            documents: Sequence[Document], language: str) -> str:
    words = _WORDS[language]

    def name(label: Label) -> str:
        return label.zh if language == "zh" else label.en

    lines = [f"# 8D: {_escaped(given.title)}", "", f"{words['status']}: {report.status.value}", "", words["note"], ""]
    for section in report.sections:
        lines += [f"## {section.section_id} {name(_TITLES[section.section_id])}", ""]
        for claim in section.claim_ids:
            row = rows[int(claim.removeprefix("claim.")) - 1]
            origin = f"; {words['source']}: {_escaped(row['source'])}" if row["source"] else ""
            lines.append(f"- {_escaped(row['fact'])} ({name(_KINDS[row['kind']])}{origin})")
        if section.status is not SectionStatus.SUPPORTED:
            lines.append(words["open"])
        lines.append("")
    if documents:
        lines += [f"## {words['files']}", ""]
        lines += [f"- {_escaped(item.title)}, v{item.version}, SHA-256 `{item.sha256}`" for item in documents]
        lines.append("")
    return "\n".join(lines)


def eight_d(given: ToolInput) -> ToolResult:
    rows = given.values.get("facts") or []
    language = str(given.values.get("language") or "zh")
    if not rows or language not in _WORDS:
        raise ToolRefused("WORK_INPUT_MISSING")
    try:
        pack, claims = _facts(rows)
        report = build_report(pack, claims, EIGHT_D)
    except ValueError:  # also pydantic's: text the pack does not accept
        raise ToolRefused("EIGHT_D_FACT_NOT_ACCEPTED") from None
    if not verify_report(pack, claims, report):
        raise ToolRefused("EIGHT_D_REPORT_NOT_REPRODUCIBLE")
    documents = given.documents.get("documents", ())
    record = {"report": report.model_dump(mode="json"), "evidence": pack.model_dump(mode="json"),
              "claims": claims.model_dump(mode="json"),
              "documents": [{"title": item.title, "version": item.version, "sha256": item.sha256} for item in documents]}
    return ToolResult(
        _OUTCOMES.get(report.status, Outcome.UNRESOLVED),
        {"8d-report.md": _render(given, rows, report, documents, language).encode("utf-8"),
         "8d-report.json": json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")},
        {"facts": len(rows), "report_status": report.status.value,
         "open_sections": [item.section_id for item in report.sections if item.status is not SectionStatus.SUPPORTED]})


WORK_KINDS = (
    WorkKind(
        "EIGHT_D_REPORT", "1", Label("8D 問題解決報告", "8D problem solving report"),
        Label("把您逐列填寫的事實整理成 D1 至 D8 報告。缺少的部分會標示為待補，不會自動填寫。",
              "Arranges the facts you enter, row by row, into a D1 to D8 report. What is missing stays open and is never "
              "filled in."), Runs.TOOL,
        inputs=(
            InputField("facts", FieldKind.TABLE, Label("事實", "Facts"), 60, columns=(
                Column("section", Label("階段", "Discipline"), tuple(
                    Choice(key, Label(f"{key} {label.zh}", f"{key} {label.en}")) for key, label in _TITLES.items())),
                Column("fact", Label("事實", "Fact"), maximum=280),
                Column("kind", Label("類型", "Type"), tuple(Choice(key, label) for key, label in _KINDS.items())),
                Column("source", Label("來源（人、地點或記錄）", "Source (person, place or record)"), required=False,
                       maximum=120))),
            InputField("documents", FieldKind.DOCUMENTS, Label("佐證文件", "Supporting documents"), 10,
                       Label("選填。報告只列出文件的版本與雜湊。", "Optional. The report lists their version and digest "
                             "only."), required=False),
            InputField("language", FieldKind.CHOICE, Label("報告語言", "Language of the report"), 1, choices=(
                Choice("zh", Label("繁體中文", "Traditional Chinese")), Choice("en", Label("英文", "English"))))),
        outputs=(OutputFile("8d-report.md", "text/markdown", Label("8D 報告", "8D report")),
                 OutputFile("8d-report.json", "application/json", Label("證據與推導記錄", "Evidence and derivation"))),
        tool=eight_d),
)
