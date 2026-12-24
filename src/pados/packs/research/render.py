# SPDX-License-Identifier: AGPL-3.0-only
"""The parts of the research files as Markdown lines and CSV."""
from __future__ import annotations

import csv
import io
from collections.abc import Sequence

from pados.packs.research.comparison import Comparison
from pados.packs.research.discussion import Sentence, Verdict
from pados.packs.research.evidence import Dossier, Item
from pados.packs.research.passages import Found
from pados.packs.research.words import Words, escaped, escaped_with_citations, csv_cell

CSV_COLUMNS = ("evidence", "hypothesis", "stance", "check", "quote", "note", "document", "version", "place", "passage",
               "file_sha256", "passage_sha256")


def _part(words: Words, key: str, lines: Sequence[str]) -> list[str]:
    return [f"## {words[key]}", "", *(lines or [words["none"]]), ""]


def head(dossier: Dossier, title: str, words: Words) -> list[str]:
    lines = [f"# {escaped(title)}", ""]
    if dossier.question:
        lines += _part(words, "question", [escaped(dossier.question)])
    if dossier.criteria:
        lines += _part(words, "criteria", [f"- {escaped(line)}" for line in dossier.criteria.splitlines() if line.strip()])
    return lines + _part(words, "hypotheses", [f"- {item.key}: {escaped(item.statement)}" for item in dossier.hypotheses])


def _where(item: Item, words: Words) -> str:
    anchor = item.anchor
    if anchor is None:
        return words[item.check.value]
    return f"{escaped(anchor.title)}, {words['version']} {anchor.version}, {escaped(anchor.place)}"


def evidence(dossier: Dossier, words: Words) -> list[str]:
    lines = []
    for item in dossier.items:
        extra = [] if item.usable else [words["not_evidence"]]
        note = [f"{words['note']}: {escaped(item.note)}"] if item.note else []
        lines.append(f"- **{item.evidence_id}** ({item.hypothesis}, {words[item.stance.value]}) "
                     f"\"{escaped(item.quote)}\" - {'; '.join([_where(item, words), *extra, *note])}")
    return _part(words, "evidence", lines)


def comparison(found: Comparison, words: Words) -> list[str]:
    def cited(ids: Sequence[str]) -> str:
        return f"[{', '.join(ids)}]" if ids else "-"

    lines = [f"| {words['hypotheses']} | {words['FOR']} | {words['AGAINST']} | {words['NEITHER']} | {words['documents']} |",
             "| --- | --- | --- | --- | --- |"]
    lines += [f"| {row.hypothesis}: {escaped(row.statement)} | {cited(row.supporting)} | {cited(row.against)} | "
              f"{cited(row.neither)} | {row.documents} |" for row in found.rows]
    return _part(words, "comparison", lines)


def gaps(found: Comparison, words: Words) -> list[str]:
    return _part(words, "gaps", [f"- {gap.about}: {words[gap.code.value]}" for gap in found.gaps])


def sources(dossier: Dossier, words: Words, notes: Sequence[Sequence[str]]) -> list[str]:
    """``notes``: for each document, what its import warned of, in words."""
    return _part(words, "sources", [
        f"- D{number}: {escaped(item.title)} ({escaped(item.file_name)}), {words['version']} {item.version}, "
        f"SHA-256 `{item.sha256}`" + "".join(f"; {note}" for note in said)
        for number, (item, said) in enumerate(zip(dossier.documents, notes, strict=True), start=1)])


def discussion(sentences: Sequence[Sentence], origin: str, words: Words) -> list[str]:
    kept = [f"{escaped_with_citations(item.text)}" + (f" ({words['no_source']})" if item.verdict is Verdict.NO_SOURCE else "")
            for item in sentences if item.kept]
    lines = [f"> {words[origin]}", "", *(line for text in kept for line in (text, ""))][:-1] if kept else []
    parts = _part(words, "discussion", lines)
    left = [f"- {escaped(item.text)} - {words[item.verdict.value]}" for item in sentences if not item.kept]
    return parts + (_part(words, "left_out", left) if left else [])


def limits(words: Words) -> list[str]:
    return _part(words, "limits", [words["limits_text"]])


def passages(found: Sequence[Found], dossier_head: list[str], words: Words) -> list[str]:
    lines = [f"- {item.hypothesis}, {item.document}: \"{escaped(item.quote)}\" - {escaped(item.anchor.title)}, "
             f"{words['version']} {item.anchor.version}, {escaped(item.anchor.place)}, {words['passage']} "
             f"{item.anchor.passage} ({words['terms']}: {escaped(', '.join(item.terms))})" for item in found]
    return [*dossier_head, *_part(words, "passages", [words["passages_text"], "", *(lines or [words["none"]])])]


def evidence_csv(dossier: Dossier) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for item in dossier.items:
        at = item.anchor
        place = [at.title, at.version, at.place, at.passage, at.file_sha256, at.passage_sha256] if at else [""] * 6
        writer.writerow([csv_cell(str(cell)) for cell in (item.evidence_id, item.hypothesis, item.stance.value,
                                                         item.check.value, item.quote, item.note, *place)])
    return out.getvalue().encode("utf-8-sig")
