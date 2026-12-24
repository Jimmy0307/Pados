# SPDX-License-Identifier: AGPL-3.0-only
"""Two questions to a language server the owner allowed on this computer. It runs only in the sandbox and changes nothing."""
from __future__ import annotations

from pados.packs.language_servers import find_name, problems
from pados.packs.language_servers.owner import Source
from pados.work_kinds.contract import FieldKind, InputField, Label, OutputFile, Runs, WorkKind
from pados.work_kinds.writing import LANGUAGE

_SERVER = InputField("server", FieldKind.LANGUAGE_SERVER, Label("語言伺服器", "Language server"), 40,
                     Label("Pyright 與 basedpyright 讀取 Python；TypeScript 讀取 TypeScript 與 JavaScript。",
                           "Pyright and basedpyright read Python; TypeScript reads TypeScript and JavaScript."))
_RECORD = OutputFile("result.json", "application/json", Label("完整紀錄", "Complete record"))
_SANDBOX_ZH = "伺服器在沙箱中讀取專案檔案的副本，沒有網路，不會修改任何檔案。"
_SANDBOX_EN = "The server reads a copy of the project's files in the sandbox, has no network and changes no file."

LANGUAGE_SERVER_SOURCE = Source()
WORK_KINDS = (
    WorkKind(
        "CODE_NAME_PLACES", "1", Label("找出名稱在哪裡定義、在哪裡使用", "Find where a name is defined and used"),
        Label(f"指定檔案、行號與名稱，由這台電腦上的語言伺服器找出它的定義與所有使用位置。{_SANDBOX_ZH}",
              f"Name a file, a line and a name in it. A language server on this computer finds its definition and its uses. {_SANDBOX_EN}"),
        Runs.TOOL,
        inputs=(_SERVER,
                InputField("file", FieldKind.TEXT, Label("檔案", "File"), 190, Label("相對於專案資料夾，例如 src/app/main.py。", "Relative to the project folder, for example "
                                                                                      "src/app/main.py.")),
                InputField("line", FieldKind.NUMBER, Label("行號", "Line"), 1_000_000, minimum=1),
                InputField("name", FieldKind.TEXT, Label("這一行中的名稱", "Name on that line"), 190),
                InputField("column", FieldKind.NUMBER, Label("第幾個字元", "Character in the line"), 1_000_000,
                           Label("只有當名稱在這一行出現不只一次時才需要，從 1 開始。", "Needed only when the name stands on that line more than once. Counts from 1."),
                           required=False, minimum=1), LANGUAGE),
        outputs=(OutputFile("name-places.md", "text/markdown", Label("報告", "Report")), OutputFile("name-places.csv", "text/csv", Label("表格", "Table")), _RECORD),
        tool=find_name.find_name, check=find_name.check, timeout_seconds=600),
    WorkKind(
        "CODE_PROBLEMS", "1", Label("列出語言伺服器回報的程式問題", "List the problems a language server reports"),
        Label(f"由這台電腦上的語言伺服器檢查專案的程式檔，列出錯誤與警告。{_SANDBOX_ZH}已安裝的套件不會交給伺服器，因此可能回報找不到套件。",
              f"A language server on this computer checks the source files of the project and lists errors and warnings. {_SANDBOX_EN} Installed packages are "
              "not given to it, so it may report packages as not found."),
        Runs.TOOL,
        inputs=(_SERVER,
                InputField("paths", FieldKind.TEXT, Label("要檢查的資料夾或檔案", "Folders or files to check"), 1500,
                           Label("每行一個，相對於專案資料夾，例如 src/app。留空則檢查整個專案。",
                                 "One on each line, relative to the project folder, for example src/app. Leave it empty for the whole project."), required=False),
                LANGUAGE),
        outputs=(OutputFile("problems.md", "text/markdown", Label("報告", "Report")), OutputFile("problems.csv", "text/csv", Label("表格", "Table")), _RECORD),
        tool=problems.find_problems, check=problems.check, timeout_seconds=600),
)
