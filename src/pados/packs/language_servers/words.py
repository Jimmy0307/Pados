# SPDX-License-Identifier: AGPL-3.0-only
"""The words of the reports, in both languages, and the parts both reports share."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

from pados.packs.language_servers.project import Project
from pados.packs.language_servers.session import LIMITS, Allowed, Asked
from pados.packs.language_servers.answer import TOO_MANY, clean
from pados.work_kinds.writing import markdown_table, plain

ROWS_SHOWN = 300  # of one table of a report; the CSV file has all
NAMES_SHOWN = 50

WORDS: dict[str, dict[str, str]] = {
    "zh": {
        "server": "語言伺服器", "files": "查看的檔案", "state": "檔案狀態（SHA-256）", "asked": "查詢", "defined": "定義的位置", "used": "使用的位置",
        "outside": "專案以外的位置", "outside_help": "只列出伺服器所說的位置，PADOS 沒有開啟這些檔案。", "library": "伺服器自帶的程式庫", "elsewhere": "其他位置（未指明）",
        "file": "檔案", "line": "行", "column": "欄", "text": "內容", "reason": "原因", "count": "數量", "kind": "種類", "rule": "規則", "message": "說明",
        "no_definition": "語言伺服器沒有回報定義。這不代表定義不存在。", "no_use": "語言伺服器沒有回報任何使用位置。", "used_outside": "專案以外的使用位置",
        "mentions": "其他出現這個名稱的地方", "mentions_help": "以下文字相同，但伺服器沒有把它們視為同一個名稱。可能是註解、字串、另一個同名的項目，或伺服器看不出來的使用。",
        "problems": "問題", "checked": "檢查的檔案", "no_problem": "語言伺服器在已檢查的檔案中沒有回報問題。",
        "no_sure_problem": "在匯入項目都找得到的檔案中，語言伺服器沒有回報問題。", "doubtful": "使用了未查看套件的檔案",
        "doubtful_help": "這些檔案有找不到的匯入項目。PADOS 不會把已安裝的套件交給語言伺服器，所以這些訊息可能不是專案的錯誤，後續的訊息也可能不正確。",
        "incomplete": "沒有完成的部分", "complete": "所有要查看的檔案都已查看，伺服器也已完成。", "left_out": "無法使用的檔案或資料夾", "skipped": "不查看的資料夾", "hashes": "結果中的檔案",
        "more": "另有 {n} 項未顯示在這裡，請見 CSV 或 JSON 檔。",
        "limits": "只查看副檔名為 {endings} 的檔案。沒有查看：已安裝的套件、隱藏的資料夾、連結，以及專案自己的設定檔（使用 PADOS 的固定設定，結果可能與您的編輯器不同）。"
                  "欄位以字元計算，從 1 開始。伺服器在沙箱中讀取檔案的副本，沒有網路，也沒有修改任何檔案。",
        "python": "Python 版本採用伺服器所知的最新版本。", "script": "JavaScript 檔案只檢查語法；TypeScript 使用嚴格模式。",
        "ERROR": "錯誤", "WARNING": "警告", "INFORMATION": "資訊", "HINT": "提示"},
    "en": {
        "server": "Language server", "files": "Files looked at", "state": "State of the files (SHA-256)", "asked": "Asked about", "defined": "Defined at", "used": "Used at",
        "outside": "Places outside of the project", "outside_help": "As the server names them. PADOS did not open these files.", "library": "library of the server",
        "elsewhere": "somewhere else, not named",
        "file": "File", "line": "Line", "column": "Column", "text": "Text", "reason": "Reason", "count": "Count", "kind": "Kind", "rule": "Rule", "message": "Message",
        "no_definition": "The language server reported no definition. That does not mean there is none.", "no_use": "The language server reported no use.", "used_outside": "Used outside of the project",
        "mentions": "Other places with this name", "mentions_help": "The same text stands here, but the server does not take it for the same name: a comment, a string, "
                    "something else with that name, or a use the server cannot see.",
        "problems": "Problems", "no_problem": "The language server reported no problem in the files that were checked.", "checked": "Files checked", "no_sure_problem": "The language server reported no problem in files whose imports were all found.",
        "doubtful": "Files that use packages which were not looked at",
        "doubtful_help": "An import of these files was not found. PADOS does not give installed packages to the language server, so these messages may be no mistake "
                         "of the project, and messages that follow from them may be wrong too.",
        "incomplete": "What was not finished", "complete": "Every file that should be looked at was looked at, and the server finished.",
        "left_out": "Files or folders that could not be used", "skipped": "Folders that are not looked at",
        "hashes": "Files in this result", "more": "{n} more are not shown here. See the CSV or JSON file.",
        "limits": "Only files ending in {endings} were looked at. Not looked at: installed packages, hidden folders, links, and the project's own settings files (PADOS uses "
                  "fixed settings, so the result can differ from your editor). Columns count characters from 1. The server read a copy of the files in a sandbox "
                  "without a network, and no file was changed.",
        "python": "The newest Python version that the server knows is assumed.", "script": "JavaScript files are checked for syntax only; TypeScript is strict.",
        "ERROR": "error", "WARNING": "warning", "INFORMATION": "information", "HINT": "hint"},
}
_REASONS = {
    "FOLDER_NOT_READABLE": ("無法讀取資料夾", "the folder cannot be read"), "FILE_IS_A_LINK": ("是連結", "it is a link"),
    "FILE_HAS_A_SECOND_NAME": ("有第二個名稱（硬連結），可能是專案外的檔案；若屬於專案，請用它的複本取代",
                               "it has a second name (a hard link), so it can be a file from outside the project; if it belongs here, replace it with a copy of itself"),
    "FOLDER_IS_A_LINK": ("是連結，不會跟隨", "the folder is a link, which is not followed"),
    "FILE_NOT_READABLE": ("無法讀取", "it cannot be read"), "FILE_TOO_LARGE": ("超過 1 MiB", "it is larger than 1 MiB"),
    "FILE_NOT_UTF8": ("不是 UTF-8 文字", "it is no UTF-8 text"), "FILE_NAME_NOT_USABLE": ("檔名無法使用", "its name cannot be used"),
    "FILE_LOOKS_LIKE_IT_HOLDS_A_KEY": ("內容看似含有金鑰", "it looks as if it holds a key"),
    "NOT_ANSWERED": ("伺服器沒有回答", "the server gave no answer")}
_UNFINISHED = {
    "DIED": ("語言伺服器中途結束，之後的部分沒有結果。", "The language server ended before it was done. What came after that has no result."),
    "TOO_MANY_PROGRAMS": ("語言伺服器表示系統拒絕再啟動程式或執行緒。沙箱同時最多允許 {n} 個；在 Linux 上，每個執行緒都算一個。",
                          "The language server says that the system refused it another program or thread. The sandbox allows {n} at a time; on Linux each thread counts."),
    "TIMEOUT": ("時間已到，之後的部分沒有結果。", "The time was over. What came after that has no result."),
    "PROTOCOL": ("語言伺服器送出無法解讀的訊息，因此停止。", "The language server sent something that cannot be read, so it was stopped."),
    "UNSETTLED": ("語言伺服器的回答直到最後仍在變動，結果可能不完整。", "The answers of the language server still changed at the end, so the result can be incomplete."),
    "NOT_CONFIRMED": ("有 {n} 個檔案沒有再次詢問，其中的問題可能不完整。", "Files that were not asked a second time: {n}. Their problems can be incomplete."),
    "FULL": ("結果太多，只保留前面的部分。", "There are too many results. Only the first ones were kept."),
    "UNUSABLE": ("有 {n} 項回答無法對應到檔案中的位置，未列入。", "Answers that name no real place in a file, left out: {n}."),
    "DEFINITION_FAILED": ("語言伺服器無法回答定義的位置。", "The language server could not answer where the name is defined."),
    "REFERENCES_FAILED": ("語言伺服器無法回答使用的位置。", "The language server could not answer where the name is used."),
    "FILES": ("有 {n} 個檔案或資料夾無法使用，列於下方。", "Files or folders that could not be used, listed below: {n}."),
    "NOT_OPENED": ("這個名稱出現在太多檔案中，有 {n} 個檔案沒有直接交給伺服器開啟，可能漏掉其中的使用位置。",
                   "The name stands in too many files. The server was not told to open {n} of them, so uses in them can be missing."),
    "NO_DEFINITION": ("沒有找到定義。", "No definition was found.")}


def reason(code: str, language: str) -> str:
    return _REASONS[code][int(language == "en")]


def unfinished_of(asked: Asked, left_out: int, unusable: int) -> list[tuple[str, int]]:
    """Closed codes with a number, for everything that keeps the result from being whole."""
    answer = asked.answer
    found = [(answer.state, 1 if answer.state != "DONE" else 0), ("UNSETTLED", len(answer.unsettled)), ("NOT_CONFIRMED", answer.unconfirmed), ("FULL", int(answer.full)),
             (TOO_MANY, LIMITS.processes if answer.detail == TOO_MANY else 0), ("UNUSABLE", unusable), *((f"{name.upper()}_FAILED", 1) for name in answer.failed), ("FILES", left_out)]
    return [(code, number) for code, number in found if number]


def shown(rows: Sequence[Sequence[object]], header: Sequence[object], words: dict[str, str]) -> list[str]:
    lines = markdown_table(header, rows[:ROWS_SHOWN])
    return [*lines, words["more"].format(n=len(rows) - ROWS_SHOWN), ""] if len(rows) > ROWS_SHOWN else lines


def head(title: str, allowed: Allowed, project: Project, words: dict[str, str]) -> list[str]:
    return [f"# {plain(title)}", "", f"- {words['server']}: {plain(allowed.server.label)} {plain(allowed.version)} (SHA-256 {allowed.sha256[:16]})",
            f"- {words['files']}: {len(project.files)}", f"- {words['state']}: {project.digest}"]


def unfinished_part(found: Iterable[tuple[str, int]], asked: Asked, words: dict[str, str], language: str) -> list[str]:
    codes = list(found)
    if not codes:
        return [words["complete"], ""]
    lines = [f"## {words['incomplete']}", "", *(f"- {_UNFINISHED[code][int(language == 'en')].format(n=number)}" for code, number in codes), ""]
    if asked.answer.errors.strip():
        lines += [f"{words['message']}: {plain(clean(asked.answer.errors, 600, asked.hidden), 700)}", ""]
    return lines


def tail(allowed: Allowed, project: Project, left_out: Sequence[tuple[str, str]], paths: Iterable[str], words: dict[str, str], language: str) -> list[str]:
    lines: list[str] = []
    if left_out:
        lines += [f"## {words['left_out']}", "", *shown([(path, reason(code, language)) for path, code in left_out], (words["file"], words["reason"]), words)]
    if named := sorted(set(paths)):
        lines += [f"## {words['hashes']}", "", *shown([(path, project.files[path].sha256) for path in named], (words["file"], "SHA-256"), words)]
    if project.skipped:
        rest = len(project.skipped) - NAMES_SHOWN
        lines += [f"{words['skipped']}: " + ", ".join(plain(clean(name, 200)) for name in project.skipped[:NAMES_SHOWN]) + (f" (+{rest})" if rest > 0 else ""), ""]
    kind = "python" if ".py" in allowed.server.languages else "script"
    return [*lines, words["limits"].format(endings=", ".join(allowed.server.languages)) + " " + words[kind], ""]


def record(allowed: Allowed, project: Project, asked: Asked, unfinished: Sequence[tuple[str, int]], left_out: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """What both JSON files say about how the result came about."""
    return {"server": {"name": allowed.server.name, "label": allowed.server.label, "version": allowed.version, "sha256": allowed.sha256},
            "complete": not unfinished, "not_finished": [{"code": code, "count": number} for code, number in unfinished],
            "left_out": [{"path": path, "reason": code} for path, code in left_out], "folders_not_looked_at": list(project.skipped),
            "refused_edits": asked.answer.asked_to_edit, "state_sha256": project.digest,
            "files": [{"path": path, "sha256": project.files[path].sha256} for path in sorted(project.files)]}


def facts(allowed: Allowed, project: Project, unfinished: Sequence[tuple[str, int]]) -> dict[str, Any]:
    """Small facts for the evidence of the step."""
    return {"server": allowed.server.name, "server_version": allowed.version, "files_looked_at": len(project.files), "state_sha256": project.digest,
            "not_finished": dict(Counter({code: number for code, number in unfinished}))}
