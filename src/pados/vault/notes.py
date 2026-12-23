# SPDX-License-Identifier: AGPL-3.0-only
"""One record as an Obsidian note, and the same note read back.

A note has two parts. Everything down to the line ``END`` is written by PADOS; what follows belongs to the person.
Text from the database is untrusted Markdown: it may hold links, HTML, front matter, Templater commands or a copy of
the ``END`` line. So long text only stands inside a code fence that is longer than any fence in it (which also
lets an edit be read back exactly), titles are escaped, and front matter strings are JSON, which YAML reads the same way.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass

END = "<!-- PADOS:GENERATED:END -->"
FORMAT = 1
NOTE_MAX_BYTES = 256 * 1024
_FIELD = re.compile(r"<!-- PADOS:FIELD:([a-z_]{1,40}) -->")
_FENCE = re.compile(r"(`{3,})(text)?")
_LINK_UNSAFE = re.compile(r"[\[\]|<>#^`%\\]")
_PUNCTUATION = re.compile(r"([\\`*_{}\[\]()<>#+!|~$%=^&@])")
# Templater can run commands it finds in a new file, also inside a code fence; the invisible space stops it.
_COMMAND, _COMMAND_SAFE = "<%", "<\u200b%"
_INTRO = ("> [!info] PADOS\n> 這是 PADOS 資料的副本。改動下方的文字不會直接改變 PADOS，只能在網頁上匯入為提案。"
          "自己的筆記請寫在最後一行標記之後。\n> A copy of PADOS data. Editing the text below changes nothing by itself; it can be "
          "imported as a proposal on the web page. Write your own notes after the last marker line.")


@dataclass(frozen=True)
class NoteField:
    """A text a person may edit and send back as a proposal (unless it was withheld)."""

    name: str
    heading: str
    text: str
    editable: bool = True


@dataclass(frozen=True)
class NoteLink:
    label: str
    key: str


@dataclass(frozen=True)
class Record:
    key: str  # "<kind>:<id>", the identity of the note across exports
    kind: str
    folder: str
    title: str
    state: str = ""
    created: str = ""
    fields: tuple[NoteField, ...] = ()
    facts: tuple[tuple[str, str], ...] = ()
    links: tuple[NoteLink, ...] = ()
    items: tuple[str, ...] = ()

    @property
    def text_hash(self) -> str:
        """What a person could have edited, as it is in PADOS now; another value at import time is a conflict."""
        return digest(json.dumps([self.title, self.state, [[item.name, item.text] for item in self.fields]],
                                 ensure_ascii=False))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def one_line(value: str) -> str:
    """Without line breaks, control characters and invisible direction marks."""
    kept = "".join(" " if unicodedata.category(ch)[0] in "CZ" else ch for ch in value)
    return " ".join(kept.split())


def escape(value: str) -> str:
    return _PUNCTUATION.sub(r"\\\1", one_line(value))


def yaml_text(value: str) -> str:
    return json.dumps(one_line(value), ensure_ascii=False).replace("<", "\\u003c")


def fenced(value: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", value)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{value.replace(_COMMAND, _COMMAND_SAFE)}\n{fence}"


def normalized(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")


def wikilink(link: NoteLink, paths: Mapping[str, str], titles: Mapping[str, str]) -> str:
    """A link by path, so two notes with one title are never mixed up; a target that is not exported is plain text."""
    title = " ".join(_LINK_UNSAFE.sub(" ", one_line(titles.get(link.key, link.key))).split()) or link.key
    path = paths.get(link.key)
    shown = f"[[{path.removesuffix('.md')}|{title}]]" if path else escape(title)
    return f"- {escape(link.label)}: {shown}"


def render(record: Record, project_id: str, paths: Mapping[str, str], titles: Mapping[str, str]) -> str:
    """The part of the note PADOS owns, ending with the ``END`` line."""
    head = ["---", f"pados_key: {yaml_text(record.key)}", f"pados_kind: {yaml_text(record.kind)}",
            f"pados_project: {yaml_text(project_id)}", f"pados_state: {yaml_text(record.state)}",
            f"pados_text: {yaml_text(record.text_hash)}", f"pados_format: {FORMAT}", f"title: {yaml_text(record.title)}",
            f"aliases: [{yaml_text(record.title)}]", f"tags: [{yaml_text('pados/' + record.kind)}]",
            f"created: {yaml_text(record.created)}", "---"]
    parts = ["\n".join(head), f"# {escape(record.title)}", _INTRO]
    if record.facts:
        parts.append("\n".join(f"- {escape(label)}: {escape(value)}" for label, value in record.facts))
    parts += [f"## {escape(item.heading)}\n\n<!-- PADOS:FIELD:{item.name} -->\n{fenced(item.text)}" for item in record.fields]
    if record.items:
        parts.append("\n".join(f"- {escape(item)}" for item in record.items))
    if record.links:
        parts.append("## 連結 Links\n\n" + "\n".join(wikilink(link, paths, titles) for link in record.links))
    return "\n\n".join([*parts, END]) + "\n"


@dataclass(frozen=True)
class ParsedNote:
    region: str
    own_text: str  # what the person wrote after the END line
    fields: Mapping[str, str]

    @property
    def region_hash(self) -> str:
        return digest(self.region)


def parse(content: str) -> ParsedNote | None:
    """The two parts of a note and its texts; ``None`` when the marker lines or fences are no longer intact."""
    lines = normalized(content).split("\n")
    fields: dict[str, str] = {}
    fence, name, start = "", "", 0
    for number, line in enumerate(lines):
        if fence:
            if line == fence:
                if name:
                    fields[name] = "\n".join(lines[start:number]).replace(_COMMAND_SAFE, _COMMAND)
                fence, name = "", ""
            continue
        opened, marked = _FENCE.fullmatch(line), _FIELD.fullmatch(line)
        if opened:
            fence, start = opened.group(1), number + 1
        elif marked:
            name = marked.group(1)
        elif line == END:
            return ParsedNote("\n".join(lines[:number + 1]) + "\n", "\n".join(lines[number + 1:]), fields)
    return None
