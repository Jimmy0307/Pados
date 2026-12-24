# SPDX-License-Identifier: AGPL-3.0-only
"""Run this project's own checks: only a command the owner registered at the terminal, only inside the sandbox."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from pados.dev_factory.project_checks.sandboxed import Checked, NotRun, last_commit, run_check
from pados.work_kinds.contract import (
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
from pados.work_kinds.writing import LANGUAGE, plain

_WORDS: dict[str, dict[str, str]] = {
    "zh": {"passed": "通過", "failed": "未通過", "stopped": "已中止", "result": "結果", "command": "指令", "commit": "檢查的 commit",
           "exit": "結束代碼", "changed": "這個指令改動了它要檢查的檔案，因此結果不算數。",
           "how": "指令在沙箱內執行：使用最後一次 commit 的檔案副本，沒有網路。尚未 commit 的修改不在檢查範圍內。完整輸出在 check-output.txt。"},
    "en": {"passed": "passed", "failed": "failed", "stopped": "stopped", "result": "Result", "command": "Command",
           "commit": "Commit that was checked", "exit": "Exit code",
           "changed": "The command changed the files it was meant to check, so its result does not count.",
           "how": "The command ran in the sandbox, on a copy of the files of the last commit and without a network. Changes that "
                  "are not committed were not checked. The complete output is in check-output.txt."},
}


def _report(title: str, check: dict[str, Any], done: Checked, language: str) -> bytes:
    words = _WORDS[language]
    state = "passed" if done.passed else "stopped" if done.stopped else "failed"
    result = words[state] + (f" ({done.stopped})" if done.stopped else "")
    lines = [f"# {plain(title)}", "", f"- {words['result']}: **{result}**",
             f"- {words['command']}: {plain(' '.join(check['argv']), 2000)}", f"- {words['commit']}: `{done.commit}`",
             f"- {words['exit']}: {'-' if done.exit_code is None else done.exit_code}", ""]
    if done.exit_code == 0 and not done.sources_unchanged:
        lines += [words["changed"], ""]
    return "\n".join([*lines, words["how"], ""]).encode()


def run_registered(given: ToolInput) -> ToolResult:
    check = given.values.get("check")
    if not isinstance(check, dict):
        raise ToolRefused("PROJECT_CHECK_NOT_REGISTERED")
    try:
        done = run_check(Path.cwd(), check, Path(str(check["area"])))
    except NotRun as exc:
        raise ToolRefused(exc.code, exc.detail) from None
    return ToolResult(Outcome.COMPLETE if done.passed else Outcome.PARTIAL,
                      {"check-report.md": _report(given.title, check, done, str(given.values["language"])),
                       "check-output.txt": done.output.encode()},
                      {"check": check["name"], "passed": done.passed, "exit_code": done.exit_code, "stopped": done.stopped,
                       "commit": done.commit, "sources_unchanged": done.sources_unchanged,
                       "processes_ended": done.processes_ended})


def commit_now(root: Path) -> dict[str, str]:
    try:
        return {"commit": last_commit(root)}
    except NotRun as exc:
        raise ToolRefused(exc.code, exc.detail) from None


WORK_KINDS = (
    WorkKind(
        "PROJECT_CHECK", "1", Label("執行這個專案自己的檢查", "Run this project's own checks"),
        Label("執行擁有者在終端機為這個專案登記的指令，例如測試。它在沙箱內使用最後一次 commit 的檔案副本，沒有網路；尚未 commit 的修改不會檢查。",
              "Runs a command the owner registered for this project at the terminal, such as its tests. It runs in a sandbox on a "
              "copy of the files of the last commit, without a network. Changes that are not committed are not checked."),
        Runs.TOOL,
        inputs=(InputField("check", FieldKind.PROJECT_CHECK, Label("檢查", "Check"), 40), LANGUAGE),
        outputs=(OutputFile("check-report.md", "text/markdown", Label("報告", "Report")),
                 OutputFile("check-output.txt", "text/plain", Label("指令的輸出", "Output of the command"))),
        tool=run_registered, timeout_seconds=600, fixes=commit_now),
)
