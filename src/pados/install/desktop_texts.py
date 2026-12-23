# SPDX-License-Identifier: AGPL-3.0-only
"""What the launcher says, in English and Traditional Chinese."""
from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any

_CHINESE = frozenset({0x04})  # the primary language of a Windows language id
TEXTS: Mapping[str, tuple[str, str]] = {
    "update.question": (
        "The new version of PADOS changes the format of your data.\n\nPADOS makes a backup first, checks it, and goes back by itself if "
        "the update does not work.\n\nUpdate now? With No, PADOS starts with the version you had.",
        "新版 PADOS 會改變資料的格式。\n\nPADOS 會先做一份備份並檢查；如果更新失敗，會自動回到原來的版本。\n\n現在更新嗎？選「否」會用原來的版本啟動。"),
    "RUNNING": ("PADOS is running.\n\nAddress: {address}\nVersion: {version}\nData: {home}",
                "PADOS 正在執行。\n\n網址：{address}\n版本：{version}\n資料：{home}"),
    "STOPPED": ("PADOS is stopped.", "PADOS 已停止。"),
    "NOT_SET_UP": ("PADOS has not been started yet. Choose PADOS in the Start menu.", "PADOS 還沒有啟動過。請在開始功能表選擇 PADOS。"),
    "FAILED": ("PADOS could not do this.\n\nCode: {code}\nThe troubleshooting guide explains the codes.",
               "PADOS 無法完成這個動作。\n\n代碼：{code}\n疑難排解文件說明各個代碼。"),
}
_YES_NO, _INFORMATION, _QUESTION, _FOREGROUND, _YES = 0x04, 0x40, 0x20, 0x10000, 6


def _language() -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    return 1 if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF in _CHINESE else 0


def _box(text: str, flags: int) -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    return int(ctypes.windll.user32.MessageBoxW(None, text, "PADOS", flags | _FOREGROUND))


def ask(key: str) -> bool:
    return _box(TEXTS[key][_language()], _YES_NO | _QUESTION) == _YES


def show(result: Mapping[str, Any]) -> None:
    text = TEXTS[str(result["status"])][_language()]
    values = {name: result.get(name) or "-" for name in ("address", "version", "home", "code")}
    _box(text.format(**values), _INFORMATION)


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>PADOS</title><meta name="viewport" content="width=device-width">
<style>body{font:18px/1.6 system-ui,"Microsoft JhengHei",sans-serif;max-width:38rem;margin:18vh auto;padding:0 1.5rem;color:#1c2430;
background:#fff}h1{font-size:1.6rem}code{background:#eef1f5;padding:.1em .35em}@media(prefers-color-scheme:dark){body{color:#e8ecf2;
background:#12161c}code{background:#262d37}}</style></head>
<body><h1>PADOS</h1><p id="text" role="status" aria-live="polite"></p><p id="more"></p><script>
const zh = navigator.language.toLowerCase().startsWith("zh");
if (zh) document.documentElement.lang = "zh-Hant";
const texts = {
  setup: ["PADOS is being set up for the first time. This takes one or two minutes.", "第一次使用，正在設定 PADOS，大約需要一到兩分鐘。"],
  update: ["The new version is being put to use. Your data is backed up first; this can take some minutes.", "正在啟用新版本。會先備份您的資料，可能需要幾分鐘。"],
  start: ["PADOS is starting.", "PADOS 正在啟動。"],
  ready: ["PADOS is ready. This page changes by itself.", "PADOS 已就緒，頁面會自動切換。"],
  problem: ["PADOS is running with the version you had before, because the update did not work. Your data is unchanged. Code: ",
    "更新沒有成功，PADOS 以原來的版本執行，您的資料沒有改變。代碼："],
  postponed: ["PADOS is running with the version you had before. The update is offered again at the next start.",
    "PADOS 以原來的版本執行。下次啟動時會再詢問是否更新。"],
  go: ["Continue", "繼續"],
  failed: ["PADOS could not start. Your data was not deleted. Code: ", "PADOS 無法啟動。您的資料沒有被刪除。代碼："],
  logs: ["What to do is in the troubleshooting guide. Details are in the folder ", "處理方法請見疑難排解文件。詳細記錄在資料夾 "],
  lost: ["The start was ended. Choose PADOS in the Start menu again.", "啟動程序已結束。請再從開始功能表選擇 PADOS。"]};
const say = (key) => texts[key][zh ? 1 : 0];
const text = document.getElementById("text"), more = document.getElementById("more");
let misses = 0;
async function look() {
  let now;
  try { now = await (await fetch(location.pathname + "/state", {cache: "no-store"})).json(); misses = 0; }
  catch { misses += 1; if (misses > 5) { text.textContent = say("lost"); return; } setTimeout(look, 1000); return; }
  if (now.state === "READY") {
    if (!now.problem) { text.textContent = say("ready"); location.replace(now.address); return; }
    text.textContent = now.problem === "UPDATE_POSTPONED" ? say("postponed") : say("problem") + now.problem;
    const link = document.createElement("a"); link.href = now.address; link.textContent = say("go"); more.replaceChildren(link); return;
  }
  if (now.state === "FAILED") {
    text.textContent = say("failed") + now.code + (now.detail ? " (" + now.detail + ")" : "");
    const code = document.createElement("code"); code.textContent = now.logs; more.replaceChildren(say("logs"), code); return;
  }
  text.textContent = say(now.step); setTimeout(look, 700);
}
look();
</script></body></html>
"""
