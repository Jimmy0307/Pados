# SPDX-License-Identifier: AGPL-3.0-only
"""Typed inputs of a step: checked and bound when a person asks, frozen in the request, loaded once at the step.

``clean``   checks the raw values against the kind's fields. A document is named by id and version only.
``bind``    looks each document up in the asking project and adds what fixes it: the digest of the original file and
            of the text the import read. A document stricter than its project is refused here and again at the step.
``write_job_inputs``  loads the frozen documents for one job, checks both digests and writes ``inputs.json`` into the
            job folder. What can not be loaded becomes a ``refused`` code there, so the step ends with a readable
            result; only an unreachable database raises, and the step is then tried again.
``model_material``  the document text a model step gets, bounded, with what was left out said in words.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from pados.enterprise.classification import DataClassification
from pados.execution.context import canonical_hash
from pados.memory.security import contains_secret
from pados.project_knowledge.errors import KnowledgeError
from pados.work_kinds.contract import Choice, FieldKind, InputField, ToolRefused, WorkKind
from pados.work_kinds.pictures import ProjectPictures
from pados.work_kinds.refusal import InputRefused
from pados.work_kinds.registry import work_kind

__all__ = ["InputRefused"]  # raised here, defined beside the pictures it is shared with
INPUTS_FILE = "inputs.json"
SCHEMA = "pados.work-inputs.v1"
SHORT_TEXT = 1000  # up to here a field holds a name or a list, and outer white space means nothing
INPUTS_MAX_CHARS = 20_000  # of one step, as stored in the request
DOCUMENT_TEXT_MAX_CHARS = 4_000_000  # of all documents of one step
MODEL_TEXT_MAX_CHARS = 6_000
_NUMBER = re.compile(r"-?[0-9]{1,12}(\.[0-9]{1,9})?")
_BOUND = ("document_id", "version", "title", "file_name", "format", "sha256", "text_sha256", "characters")



class DocumentReader(Protocol):
    def exact_version(self, project_id: str, document_id: str, version: int) -> dict[str, Any]: ...


# --- clean ------------------------------------------------------------------------------------------------------------
def _text(value: object, limit: int, name: str) -> str:
    # A long text can begin with the empty first cell of a table or the indentation of code, so only its end is cut.
    cleaned = None if not isinstance(value, str) else value.strip() if limit <= SHORT_TEXT or not value.strip() else value.rstrip()
    if cleaned is None or len(cleaned) > limit or any(
            unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} and ch not in "\n\t\r" for ch in cleaned):
        raise InputRefused("WORK_INPUT_INVALID", name)
    if contains_secret(cleaned):
        raise InputRefused("WORK_TEXT_LOOKS_LIKE_A_KEY", name)
    return cleaned


def _choice(value: object, choices: Sequence[Choice], name: str) -> str:
    if value not in {item.value for item in choices}:
        raise InputRefused("WORK_INPUT_INVALID", name)
    return str(value)


def _number(field: InputField, value: object) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not _NUMBER.fullmatch(text) or not field.minimum <= Decimal(text) <= field.maximum:
        raise InputRefused("WORK_NUMBER_INVALID", f"{field.name} ({field.minimum} - {field.maximum})")
    return text


def _table(field: InputField, value: object) -> list[dict[str, str]]:
    if not isinstance(value, list) or len(value) > field.maximum:
        raise InputRefused("WORK_INPUT_INVALID", field.name)
    cleaned: list[dict[str, str]] = []
    for number, row in enumerate(value, start=1):
        if not isinstance(row, dict) or set(row) - {column.name for column in field.columns}:
            raise InputRefused("WORK_INPUT_INVALID", field.name)
        if not any(str(cell).strip() for cell in row.values()):
            continue
        cells: dict[str, str] = {}
        for column in field.columns:
            where = f"{field.name} {number}: {column.name}"
            cell = _text(row.get(column.name, ""), column.maximum, where)
            if column.required and not cell:
                raise InputRefused("WORK_INPUT_MISSING", where)
            cells[column.name] = _choice(cell, column.choices, where) if column.choices and cell else cell
        cleaned.append(cells)
    return cleaned


def _documents(field: InputField, value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > field.maximum:
        raise InputRefused("WORK_INPUT_INVALID", field.name)
    chosen: list[dict[str, Any]] = []
    for item in value:
        version = item.get("version") if isinstance(item, dict) else None
        if not isinstance(item, dict) or not isinstance(item.get("document_id"), str) \
                or not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise InputRefused("WORK_INPUT_INVALID", field.name)
        chosen.append({"document_id": item["document_id"], "version": version})
    if len({item["document_id"] for item in chosen}) != len(chosen):
        raise InputRefused("WORK_INPUT_INVALID", field.name)
    return chosen


def _pictures(field: InputField, value: object) -> list[dict[str, Any]]:
    paths = [item.get("path") if isinstance(item, dict) else None for item in value] if isinstance(value, list) else []
    if not paths or len(paths) > field.maximum or len(set(map(str, paths))) != len(paths) \
            or not all(isinstance(path, str) and path for path in paths):
        raise InputRefused("WORK_INPUT_INVALID", field.name)
    return [{"path": path} for path in paths]


def clean(kind: WorkKind, raw: Mapping[str, Any]) -> dict[str, Any]:
    if unknown := set(raw) - {field.name for field in kind.inputs}:
        raise InputRefused("WORK_INPUT_INVALID", ", ".join(sorted(map(str, unknown))))
    values: dict[str, Any] = {}
    for field in kind.inputs:
        value = raw.get(field.name)
        if value in (None, "", []):
            if field.required:
                raise InputRefused("WORK_INPUT_MISSING", field.name)
            continue
        found: Any
        if field.kind is FieldKind.DOCUMENTS:
            found = _documents(field, value)
        elif field.kind is FieldKind.PICTURES:
            found = _pictures(field, value)
        elif field.kind is FieldKind.TABLE:
            found = _table(field, value)
        elif field.kind is FieldKind.CHOICE:
            found = _choice(value, field.choices, field.name)
        elif field.kind is FieldKind.NUMBER:
            found = _number(field, value)
        else:
            found = _text(value, field.maximum, field.name)
        if not found and field.required:
            raise InputRefused("WORK_INPUT_MISSING", field.name)
        values[field.name] = found
    if kind.check is not None:
        try:
            kind.check(values)
        except ToolRefused as exc:
            raise InputRefused(exc.code, exc.where) from None
    return values


# --- bind -------------------------------------------------------------------------------------------------------------
def _load(reader: DocumentReader, project_id: str, level: DataClassification, item: Mapping[str, Any]) -> dict[str, Any]:
    try:
        found = reader.exact_version(project_id, str(item["document_id"]), int(item["version"]))
    except KnowledgeError as exc:
        if exc.code == "KNOWLEDGE_NOT_FOUND":
            raise InputRefused("WORK_DOCUMENT_NOT_FOUND", str(item.get("title") or item["document_id"])) from None
        raise
    if not level.permits(DataClassification(found["classification"])):
        raise InputRefused("WORK_DOCUMENT_ABOVE_PROJECT_LEVEL", str(found["title"]))
    return found


def _fixed(field: InputField, item: Mapping[str, Any]) -> tuple[str, ...]:
    return (*_BOUND, "source_sha256") if item["format"] in field.exact else _BOUND


def _named(kind: WorkKind, values: Mapping[str, Any],
           wanted: FieldKind = FieldKind.DOCUMENTS) -> list[tuple[InputField, list[dict[str, Any]]]]:
    return [(field, values[field.name]) for field in kind.inputs if field.kind is wanted and field.name in values]


def _bound_pictures(kind: WorkKind, values: Mapping[str, Any], level: Callable[[], DataClassification],
                    pictures: Callable[[], ProjectPictures] | None) -> dict[str, Any]:
    chosen = _named(kind, values, FieldKind.PICTURES)
    if not chosen:
        return {}
    if pictures is None:
        raise InputRefused("WORK_PICTURES_NOT_AVAILABLE")
    source, permitted = pictures(), level()
    return {field.name: [source.found(str(item["path"]), permitted) for item in items] for field, items in chosen}


def bind(kind: WorkKind, raw: Mapping[str, Any], *, project_id: str, level: Callable[[], DataClassification],
         reader: DocumentReader, pictures: Callable[[], ProjectPictures] | None = None) -> dict[str, Any]:
    """The values to freeze. Reads the corpus database only when a document or picture is named."""
    values = clean(kind, raw)
    bound = {**values, **_bound_pictures(kind, values, level, pictures)}
    characters = 0
    for field, chosen in _named(kind, values):
        found = [_load(reader, project_id, level(), item) for item in chosen]
        for item in found:
            if field.formats and item["format"] not in field.formats:
                raise InputRefused("WORK_DOCUMENT_FORMAT_NOT_SUPPORTED", str(item["title"]))
            if not item["characters"]:
                raise InputRefused("WORK_DOCUMENT_HAS_NO_TEXT", str(item["title"]))
            characters += int(item["characters"])
            if item["format"] in field.exact and item["source_sha256"] is None and int(item["characters"]) <= DOCUMENT_TEXT_MAX_CHARS:
                raise InputRefused("WORK_DOCUMENT_IMPORT_AGAIN", str(item["title"]))
        bound[field.name] = [{key: item[key] for key in _fixed(field, item)} for item in found]
    if characters > DOCUMENT_TEXT_MAX_CHARS or len(json.dumps(bound, ensure_ascii=False)) > INPUTS_MAX_CHARS:
        raise InputRefused("WORK_INPUT_TOO_LARGE")
    return bound


def raw_values(kind: WorkKind, bound: Mapping[str, Any]) -> dict[str, Any]:
    """What a person chose, without what ``bind`` added; to bind the same choice again."""
    names = {field.name for field, _ in _named(kind, bound)}
    pictures = {field.name for field, _ in _named(kind, bound, FieldKind.PICTURES)}
    return {name: [{"document_id": item["document_id"], "version": item["version"]} for item in value]
            if name in names else [{"path": item["path"]} for item in value] if name in pictures else value
            for name, value in bound.items()}


def digest(kind_id: str, values: Mapping[str, Any]) -> str:
    return canonical_hash({"kind": kind_id, "values": dict(values)})


def summary(kind: WorkKind, values: Mapping[str, Any]) -> list[str]:
    """Lines for the approval: which documents at which version, and how much of everything else."""
    lines: list[str] = []
    for field in kind.inputs:
        value = values.get(field.name)
        if value is None:
            continue
        if field.kind is FieldKind.DOCUMENTS:
            lines += [f"{item['title']} (v{item['version']}, sha256 {item['sha256'][:12]})" for item in value]
        elif field.kind is FieldKind.PICTURES:
            lines += [f"{item['path']} ({item['width']} x {item['height']}, sha256 {item['sha256'][:12]})" for item in value]
        elif field.kind is FieldKind.TABLE:
            lines.append(f"{field.label.en}: {len(value)} rows")
        else:
            lines.append(f"{field.label.en}: {str(value)[:120]}")
    return lines


# --- at the step ------------------------------------------------------------------------------------------------------
def frozen_step(body: str, sequence: int) -> dict[str, Any] | None:
    """The kind and values of one step from the stored request body, checked against their digest."""
    try:
        steps = json.loads(body)["work"]["steps"]
    except (ValueError, KeyError, TypeError):
        return None
    step = steps.get(str(sequence)) if isinstance(steps, dict) else None
    if step is None:
        return None
    if digest(str(step["kind"]), step["values"]) != step["digest"]:
        raise InputRefused("WORK_INPUT_DIGEST_MISMATCH")
    return dict(step)


def _payload(step: Mapping[str, Any], *, project_id: str, level: DataClassification, reader: DocumentReader,
             folder: Path, pictures: Callable[[], ProjectPictures] | None) -> dict[str, Any]:
    kind = work_kind(str(step["kind"]))
    if kind is None or kind.version != step["kind_version"]:
        raise InputRefused("WORK_KIND_NOT_AVAILABLE")
    values, documents = dict(step["values"]), {}
    for field, chosen in _named(kind, values):
        loaded: list[dict[str, Any]] = []
        for item in chosen:
            found = _load(reader, project_id, level, item)
            if any(found[key] != item.get(key) for key in _fixed(field, found) if key.endswith("sha256")):
                raise InputRefused("WORK_DOCUMENT_CHANGED")
            exact = found["format"] in field.exact
            passages = [{**unit, "source": unit["source"] if exact else None} for unit in found["units"]]
            loaded.append({**{key: found[key] for key in ("document_id", "version", "title", "file_name", "format",
                                                          "sha256", "warnings")}, "passages": passages})
        documents[field.name] = loaded
        del values[field.name]
    shown = [item for field, items in _named(kind, values, FieldKind.PICTURES) for item in items]
    for field, _ in _named(kind, values, FieldKind.PICTURES):
        del values[field.name]
    if shown and pictures is None:
        raise InputRefused("WORK_PICTURES_NOT_AVAILABLE")
    return {"title": step["title"], "text": step["text"], "values": values, "documents": documents,
            **({"pictures": pictures().stored(folder, shown, level)} if shown and pictures else {})}


def shows_pictures(kind_id: str) -> bool:
    """Whether a step of this kind works with pictures. An unknown kind counts as one, so it is kept here too."""
    kind = work_kind(kind_id)
    return kind is None or any(field.kind is FieldKind.PICTURES for field in kind.inputs)


def request_shows_pictures(body: str, sequence: int | None) -> bool:
    """The same for one step of a stored request, or for any of its steps when none is named. A step without typed
    inputs is only the text of the request. What can not be read counts as pictures."""
    try:
        document = json.loads(body)
    except ValueError:
        return False  # plain text, as before typed inputs existed
    if not isinstance(document, dict) or document.get("work") is None:
        return False
    try:
        steps = document["work"]["steps"]
        wanted = [steps.get(str(sequence))] if sequence is not None else list(steps.values())
        return any(step is not None and shows_pictures(str(step["kind"])) for step in wanted)
    except (AttributeError, KeyError, TypeError):
        return True


def job_holds_pictures(folder: Path) -> bool:
    """Whether the frozen input of a job names pictures, whatever kind it says it is."""
    path = folder / INPUTS_FILE
    if not path.is_file():
        return False
    try:
        return bool(json.loads(path.read_text(encoding="utf-8")).get("pictures"))
    except (OSError, ValueError, AttributeError):
        return True


def write_job_inputs(folder: Path, body: str, sequence: int, *, project_id: str, level: DataClassification,
                     reader: Callable[[], DocumentReader],
                     pictures: Callable[[], ProjectPictures] | None = None) -> Path | None:
    """``inputs.json`` for one job, or None for a step without typed inputs."""
    try:
        step = frozen_step(body, sequence)
        if step is None:
            return None
        payload = _payload(step, project_id=project_id, level=level, reader=reader(), folder=folder, pictures=pictures)
    except InputRefused as exc:
        payload = {"refused": exc.code}
    path = folder / INPUTS_FILE
    path.write_text(json.dumps({"schema": SCHEMA, **payload}, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    return path


def model_material(folder: Path, request_text: str) -> str:
    """The request text and, when the step names documents, the beginning of their text in the order chosen."""
    path = folder / INPUTS_FILE
    if not path.is_file():
        return request_text
    given = json.loads(path.read_text(encoding="utf-8"))
    if given.get("refused"):
        raise InputRefused(str(given["refused"]))
    documents = [item for items in given["documents"].values() for item in items]
    if not documents:
        return request_text
    share = MODEL_TEXT_MAX_CHARS // len(documents)
    parts = [request_text] if request_text else []
    for item in documents:
        whole = "\n".join(str(unit["text"]) for unit in item["passages"])
        cut = f" (only the first {share} of {len(whole)} characters)" if len(whole) > share else ""
        parts.append(f"Document: {item['title']}, version {item['version']}{cut}\n{whole[:share]}")
    return "\n\n".join(parts)


def document_ids(folder: Path) -> list[str]:
    """The documents one job's frozen input holds the text of."""
    path = folder / INPUTS_FILE
    if not path.is_file():
        return []
    given = json.loads(path.read_text(encoding="utf-8"))
    return sorted({str(item["document_id"]) for items in given.get("documents", {}).values() for item in items})


def left_out(values: Mapping[str, Any]) -> list[str]:
    """Titles of the documents a model step reads only in part, to say so before a person approves."""
    documents = [item for value in values.values() if isinstance(value, list) for item in value
                 if isinstance(item, dict) and "characters" in item]
    share = MODEL_TEXT_MAX_CHARS // max(1, len(documents))
    return [str(item["title"]) for item in documents if int(item["characters"]) > share]
