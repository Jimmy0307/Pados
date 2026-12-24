# SPDX-License-Identifier: AGPL-3.0-only
"""The kinds this installation has: the two built in, and every ``pados/<area>/<package>/work_kinds.py``.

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

from pados.work_kinds.contract import FieldKind, InputField, Label, Runs, WorkKind
from pados.work_kinds.project_checks import ProjectCheck

CHECK, SUMMARY = "CHECK_LINKS", "SUMMARIZE"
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
)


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


def work_kind(kind_id: str) -> WorkKind | None:
    return discover().kinds.get(kind_id)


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


def _field_view(field: InputField, checks: tuple[ProjectCheck, ...]) -> dict[str, Any]:
    """A registered command is chosen by name, so the form gets a plain list."""
    if field.kind is not FieldKind.PROJECT_CHECK:
        return asdict(field)
    shown = [{"value": item.name, "label": {"zh": text, "en": text}} for item in checks
             for text in [f"{item.name}: {' '.join(item.argv)[:120]}"]]
    return {**asdict(field), "kind": FieldKind.CHOICE.value, "choices": shown}


def kind_view(kind: WorkKind, checks: tuple[ProjectCheck, ...] = ()) -> dict[str, Any]:
    """The schema the web form is drawn from. ``checks`` are the commands registered for the project it is for."""
    return {"id": kind.kind_id, "version": kind.version, "label": asdict(kind.label), "help": asdict(kind.help),
            "runs": kind.runs.value, "acceptable": kind.runs is not Runs.LOCAL_MODEL,
            "inputs": [_field_view(item, checks) for item in kind.inputs], "outputs": [asdict(item) for item in kind.outputs]}
