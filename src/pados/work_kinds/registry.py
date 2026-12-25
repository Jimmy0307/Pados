# SPDX-License-Identifier: AGPL-3.0-only
"""The kinds this installation has: the three built in, and every ``pados/<area>/<package>/work_kinds.py``.

Only code installed with PADOS is looked at, never a project folder or a setting. A module that does not load, or that
repeats an id, is left out and named in ``problems`` instead of taking the server down.
"""
from __future__ import annotations

import importlib
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any

from pados.pictures.contract import MAX_PICTURES
from pados.work_kinds.contract import FieldKind, InputField, Label, Runs, WorkKind
from pados.work_kinds.language_servers import AllowedServer, ServerSource
from pados.work_kinds.project_checks import ProjectCheck

CHECK, SUMMARY, DESCRIBE = "CHECK_LINKS", "SUMMARIZE", "DESCRIBE_PICTURE"
MODULE = "work_kinds"
_PACKAGE = Path(__file__).resolve().parents[1]
_COMMAND_PREFIX = "kind_"

BUILT_IN = (
    WorkKind(CHECK, "1", Label("檢查 Markdown 連結", "Check Markdown links"),
             Label("檢查專案資料夾中每個 Markdown 相對連結是否存在。", "Checks that every relative Markdown link in the "
                   "project folder resolves."), Runs.LINK_CHECK),
    WorkKind(SUMMARY, "1", Label("用本機模型寫摘要草稿", "Draft a summary with the local model"),
             Label("本機模型依您輸入的文字或所選文件寫出草稿。草稿不是已接受的結果。",
                   "The local model drafts a summary of your text or of the chosen documents. A draft is not an accepted "
                   "result."), Runs.LOCAL_MODEL,
             inputs=(InputField("documents", FieldKind.DOCUMENTS, Label("要摘要的文件", "Documents to summarize"), 5,
                                Label("選填。沒有選擇時，摘要您輸入的文字。",
                                      "Optional. Without a choice, your own text is summarized."), required=False),)),
    WorkKind(DESCRIBE, "1", Label("用本機模型描述或讀出圖片（草稿）", "Describe or read pictures with a local model (draft)"),
             Label("本機模型看專案資料夾中的圖片，寫出內容或圖中文字。模型可能看錯，草稿不是已接受的結果。",
                   "A local model looks at pictures in the project folder and drafts what they show or say. It can be "
                   "wrong. A draft is not an accepted result."), Runs.LOCAL_MODEL,
             inputs=(InputField("pictures", FieldKind.PICTURES, Label("圖片", "Pictures"), MAX_PICTURES,
                                Label("專案資料夾中的 PNG 或 JPEG。位置等中繼資料不會交給模型。",
                                      "PNG or JPEG files in the project folder. Metadata such as the place is not given "
                                      "to the model.")),)),
)
MODEL_TASK = MappingProxyType({  # what the approved step asks of the model, before the person's title
    SUMMARY: "Summarize briefly, in the language of the text",
    DESCRIBE: "Say what the pictures show and write out text in them, in the language of this request"})


@dataclass(frozen=True)
class Found:
    kinds: MappingProxyType[str, WorkKind]
    problems: tuple[str, ...]


def _module_names() -> list[str]:
    return [".".join((_PACKAGE.name, *path.relative_to(_PACKAGE).with_suffix("").parts))
            for path in sorted(_PACKAGE.glob(f"*/*/{MODULE}.py"))]


@lru_cache(maxsize=1)
def discover() -> Found:
    kinds = {kind.kind_id: kind for kind in BUILT_IN}
    problems: list[str] = []
    for name in _module_names():
        try:
            declared = tuple(importlib.import_module(name).WORK_KINDS)
        except Exception as exc:  # noqa: BLE001 - one broken pack must not stop the server
            problems.append(f"{name}: {type(exc).__name__}")
            continue
        for kind in declared:
            if isinstance(kind, WorkKind) and kind.runs is Runs.TOOL and kind.kind_id not in kinds:
                kinds[kind.kind_id] = kind
            else:
                problems.append(f"{name}: {getattr(kind, 'kind_id', type(kind).__name__)}")
    return Found(MappingProxyType(kinds), tuple(problems))


def language_server_source() -> ServerSource | None:
    """The first installed pack that knows language servers."""
    for name in _module_names():
        try:
            source: ServerSource | None = getattr(importlib.import_module(name), "LANGUAGE_SERVER_SOURCE", None)
        except Exception:  # noqa: BLE001 - ``discover`` names the broken pack
            continue
        if source is not None:
            return source
    return None


def work_kind(kind_id: str) -> WorkKind | None:
    return discover().kinds.get(kind_id)


def model_kinds() -> frozenset[str]:
    return frozenset(kind.kind_id for kind in discover().kinds.values() if kind.runs is Runs.LOCAL_MODEL)


def model_refusal(kind: WorkKind, ready: bool | frozenset[str]) -> str | None:
    """Why no model can do this kind now. ``ready`` holds the kinds one can do, or one answer for all of them."""
    if kind.runs is not Runs.LOCAL_MODEL or (ready if isinstance(ready, bool) else kind.kind_id in ready):
        return None
    return "NO_LOCAL_MODEL_SEES_PICTURES" if kind.kind_id == DESCRIBE else "LOCAL_MODEL_NOT_READY"


def command_id(kind: WorkKind) -> str | None:
    """The registered command an approval names; None for a model, which has no command."""
    if kind.runs is Runs.LINK_CHECK:
        return "markdown_reference_check"
    return f"{_COMMAND_PREFIX}{kind.kind_id.lower()}" if kind.runs is Runs.TOOL else None


def kind_of_command(command: str | None) -> WorkKind | None:
    if not command or not command.startswith(_COMMAND_PREFIX):
        return None
    kind = work_kind(command.removeprefix(_COMMAND_PREFIX).upper())
    return kind if kind is not None and command_id(kind) == command else None


def labelled(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Plan steps with the shown name of their kind; the stored plan and its digest keep the id only."""
    kinds = discover().kinds
    return [{**step, "kind_label": asdict(kinds[step["work_kind"]].label) if step.get("work_kind") in kinds else None}
            for step in steps]


def _field_view(field: InputField, checks: tuple[ProjectCheck, ...], servers: tuple[AllowedServer, ...]) -> dict[str, Any]:
    """What the owner allowed is chosen by name, so the form gets a plain list."""
    if field.kind is FieldKind.PROJECT_CHECK:
        named = [(item.name, f"{item.name}: {' '.join(item.argv)[:120]}") for item in checks]
    elif field.kind is FieldKind.LANGUAGE_SERVER:
        named = [(item.name, f"{item.label} {item.version}") for item in servers]
    else:
        return asdict(field)
    shown = [{"value": name, "label": {"zh": text, "en": text}} for name, text in named]
    return {**asdict(field), "kind": FieldKind.CHOICE.value, "choices": shown}


def kind_view(kind: WorkKind, checks: tuple[ProjectCheck, ...] = (), servers: tuple[AllowedServer, ...] = ()) -> dict[str, Any]:
    """The schema the web form is drawn from. ``checks`` are the commands registered for the project it is for, ``servers``
    the language servers allowed on this computer."""
    return {"id": kind.kind_id, "version": kind.version, "label": asdict(kind.label), "help": asdict(kind.help),
            "runs": kind.runs.value, "acceptable": kind.runs is not Runs.LOCAL_MODEL,
            "inputs": [_field_view(item, checks, servers) for item in kind.inputs], "outputs": [asdict(item) for item in kind.outputs]}
