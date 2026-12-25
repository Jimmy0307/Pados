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
    "migrate.question": (
        "The data in use has the format of an older version of PADOS, for example after switching back to it.\n\nPADOS can bring it to the "
        "format of this version. It makes a backup first and checks it.\n\nDo this now? With No, PADOS does not start.",
        "目前使用的資料是舊版 PADOS 的格式，例如切換回舊資料之後。\n\nPADOS 可以把它轉換成這個版本的格式，並會先做一份備份並檢查。\n\n"
        "現在轉換嗎？選「否」則不會啟動 PADOS。"),
    "RUNNING": ("PADOS is running.\n\nAddress: {address}\nVersion: {version}\nData: {home}",
                "PADOS 正在執行。\n\n網址：{address}\n版本：{version}\n資料：{home}"),
    "PORT_CHANGED": ("The address is new: PADOS uses port {to} and not {from}, because another program had that port. Renew your bookmarks; the "
                     "old address can lead to another program.",
                     "網址已變更：連接埠 {from} 被其他程式占用，PADOS 改用 {to}。請更新書籤，舊網址可能會連到其他程式。"),
    "STOPPED": ("PADOS is stopped.", "PADOS 已停止。"),
    "NOT_SET_UP": ("PADOS has not been started yet. Choose PADOS in the Start menu.", "PADOS 還沒有啟動過。請在開始功能表選擇 PADOS。"),
    "BUSY": ("PADOS is busy, for example with an update, a backup or a command in a terminal. It was not interrupted.\n\n"
             "Wait until that has finished, then try again.",
             "PADOS 正忙著執行工作，例如更新、備份或終端機中的指令，因此沒有中斷它。\n\n請等工作完成後再試一次。"),
    "FAILED": ("PADOS could not do this.\n\nCode: {code}\nThe troubleshooting guide explains the codes.",
               "PADOS 無法完成這個動作。\n\n代碼：{code}\n疑難排解文件說明各個代碼。"),
}
_BY_CODE = {"PADOS_BUSY": "BUSY", "DATABASE_IN_USE": "BUSY", "DATABASE_WORK_RUNS": "BUSY"}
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
    text = TEXTS[_BY_CODE.get(str(result.get("code")), str(result["status"]))][_language()]
    values = {name: result.get(name) or "-" for name in ("address", "version", "home", "code")}
    moved = result.get("port_changed")
    more = "\n\n" + TEXTS["PORT_CHANGED"][_language()].format_map(moved) if moved else ""
    _box(text.format(**values) + more, _INFORMATION)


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
  problem: ["PADOS is running with the version you had before, because the update did not work. If the update had already changed data, PADOS put it back from the backup it made and checked before. Code: ",
    "更新沒有成功，PADOS 以原來的版本執行。如果更新已經改變了資料，PADOS 已用更新前做好並檢查過的備份還原。代碼："],
  interrupted: ["An update had been interrupted. PADOS put your data back from the backup it made before that update.",
    "先前的更新被中斷。PADOS 已用更新前的備份還原您的資料。"],
  postponed: ["PADOS is running with the version you had before. The update is offered again at the next start.",
    "PADOS 以原來的版本執行。下次啟動時會再詢問是否更新。"],
  moved: ["PADOS has a new address, because another program uses the port it had. Renew your bookmarks: the old address can lead to another program. New port: ",
    "PADOS 的網址已變更，因為原來的連接埠被其他程式占用。請更新書籤，舊網址可能會連到其他程式。新的連接埠："],
  before: [". Before: ", "。原來是："],
  keys: ["The data of PADOS is at a new place. Windows keeps passwords and keys for the earlier place, also on the earlier computer. PADOS has made its own again. If you use model services, enter their keys again.",
    "PADOS 的資料已移到新的位置。密碼與金鑰仍留在原來位置（或原來電腦）的 Windows 裡。PADOS 已重新產生自己的密碼；如果您使用模型服務，請重新輸入它們的金鑰。"],
  go: ["Continue", "繼續"],
  failed: ["PADOS could not start. Code: ", "PADOS 無法啟動。代碼："],
  DATABASE_MISSING: ["PADOS does not find its database, and it does not make a new one, because then your data would seem to be gone. The data folder and the backups in it were left as they are. Restore a backup, or see DATABASE_MISSING in the troubleshooting guide.",
    "PADOS 找不到它的資料庫，也不會自行建立新的空資料庫，以免看起來像資料全部消失。資料夾與其中的備份都沒有更動。請還原備份，或參考疑難排解文件的 DATABASE_MISSING。"],
  FOLDER_OF_ADMINISTRATORS: ["PADOS ran once as administrator, and your account cannot open folders that it made then. Nothing was changed. To repair this, start PADOS once as administrator: right-click PADOS in the Start menu and choose “Run as administrator”, or run “pados up” in a terminal that you opened as administrator. Then restart Windows and start PADOS normally.",
    "PADOS 曾經以系統管理員身分執行，當時建立的資料夾您的帳號無法開啟。內容都沒有更動。修復方法：以系統管理員身分啟動 PADOS 一次。在開始功能表的 PADOS 上按右鍵，選擇「以系統管理員身分執行」，或在以系統管理員身分開啟的終端機執行「pados up」。接著重新啟動 Windows，再以一般方式啟動 PADOS。"],
  HOME_NOT_EMPTY: ["The folder for the data already has files that PADOS did not make. Nothing in it was changed. Install PADOS again with an empty or a new data folder.",
    "資料要使用的資料夾裡已有不是 PADOS 建立的檔案，內容都沒有更動。請重新安裝 PADOS，並選擇空的或新的資料夾。"],
  PORT_IN_USE: ["Another program uses the port of PADOS, and PADOS may not choose another one: the environment variable PADOS_API_PORT names it, or other computers know the address (remote configuration). End the other program, or change the port there.",
    "其他程式占用了 PADOS 的連接埠，而 PADOS 不能自行更換：這個連接埠由環境變數 PADOS_API_PORT 指定，或其他電腦已使用這個網址（遠端設定）。請結束那個程式，或在該處更改連接埠。"],
  DATABASE_WORK_RUNS: ["A backup, a restore or a migration works on the data of PADOS, so nothing was changed. Wait until it has finished, then choose PADOS again.",
    "備份、還原或資料移轉正在處理 PADOS 的資料，因此沒有做任何變更。請等它完成後再選擇 PADOS。"],
  PADOS_BUSY: ["Another PADOS command is at work. Wait until it has finished, then choose PADOS again.", "另一個 PADOS 指令正在執行。請等它完成後再選擇 PADOS。"],
  UPDATE_NOT_UNDONE: ["An update was interrupted, and your data could not be put back yet. The backup from before the update is kept. Choose PADOS again; if this stays, see UPDATE_NOT_UNDONE in the troubleshooting guide.",
    "更新被中斷，而且還無法還原您的資料。更新前的備份仍然保留。請再選擇一次 PADOS；如果問題仍在，請參考疑難排解文件的 UPDATE_NOT_UNDONE。"],
  MIGRATIONS_PENDING: ["Your data has the format of an older version and was not converted. Choose PADOS again and answer Yes.", "您的資料是舊版本的格式，還沒有轉換。請再選擇一次 PADOS，並回答「是」。"],
  RUNTIME_IN_USE: ["Another program has files of PADOS open, so PADOS could not renew its program files. Your data is not affected. Choose PADOS in the Start menu again. If it happens again, wait a minute or restart the computer. If that does not help, this account may not be allowed to change the data folder of PADOS.", "其他程式正在使用 PADOS 的檔案，因此 PADOS 無法更新自己的程式檔案。您的資料不受影響。請再從開始功能表選擇一次 PADOS。如果再次發生，請稍候一分鐘或重新開機。如果仍然無效，可能是這個帳號沒有權限變更 PADOS 的資料資料夾。"],
  RUNTIME_DAMAGED: ["A program file is damaged. Your data is not affected. Run the PADOS setup program again; it repairs the program.", "有程式檔案損壞，您的資料不受影響。請重新執行 PADOS 安裝程式來修復。"],
  DATA_ON_NETWORK_FOLDER: ["The folder PADOS-Data lies in a network folder. Two computers could use the database at once and destroy it. Nothing was changed. Put the folder of PADOS on a disk of this computer.",
    "PADOS-Data 資料夾位於網路資料夾。兩台電腦可能同時使用資料庫而造成損壞。內容都沒有更動。請把 PADOS 的資料夾放在這台電腦的磁碟上。"],
  DATA_DISK_WITHOUT_RIGHTS: ["The folder PADOS-Data lies on a disk without access rights (FAT or exFAT, as on many USB sticks). Other accounts could read your data there. Nothing was changed. Use a disk with NTFS.",
    "PADOS-Data 資料夾位於沒有存取權限功能的磁碟（FAT 或 exFAT，許多隨身碟都是），其他帳號可能會讀到您的資料。內容都沒有更動。請使用 NTFS 磁碟。"],
  DATA_OF_ANOTHER_ACCOUNT: ["The folder PADOS-Data belongs to another account of Windows, for example one on another computer. Nothing was changed. Stop PADOS there, copy (do not move) the folder of PADOS to a disk, and copy it here from the disk to a folder of this computer. Start PADOS from that folder.",
    "PADOS-Data 資料夾屬於另一個 Windows 帳號，例如另一台電腦上的帳號。內容都沒有更動。請在那台電腦停止 PADOS，把 PADOS 的資料夾複製（不要移動）到磁碟，再從磁碟複製到這台電腦的資料夾，並從那裡啟動 PADOS。"],
  DATA_FOLDER_NOT_WRITABLE: ["PADOS cannot write into the folder PADOS-Data. The disk is write-protected, or the folder belongs to another account. Nothing was changed. Copy the folder of PADOS to a place where you may write.",
    "PADOS 無法寫入 PADOS-Data 資料夾。磁碟可能有寫入保護，或資料夾屬於其他帳號。內容都沒有更動。請把 PADOS 的資料夾複製到您可以寫入的位置。"],
  HOME_PATH_TOO_LONG: ["The path of the data folder is too long for Windows. Install PADOS again with a shorter data folder.", "資料資料夾的路徑太長，Windows 無法使用。請重新安裝 PADOS，並選擇較短的資料夾。"],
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
    if (!now.problem && !now.moved && !now.keys) { text.textContent = say("ready"); location.replace(now.address); return; }
    const notes = [...(now.moved ? [say("moved") + now.moved.to + say("before") + now.moved.from] : []), ...(now.keys ? [say("keys")] : [])];
    const lines = (list) => list.flatMap((note) => [note, document.createElement("br")]);
    const link = document.createElement("a"); link.href = now.address; link.textContent = say("go");
    if (!now.problem) { text.textContent = notes[0]; more.replaceChildren(...lines(notes.slice(1)), link); return; }
    text.textContent = now.problem === "UPDATE_POSTPONED" ? say("postponed") : now.problem === "UPDATE_INTERRUPTED" ? say("interrupted") : say("problem") + now.problem;
    more.replaceChildren(...lines(notes), link); return;
  }
  if (now.state === "FAILED") {
    text.textContent = say("failed") + now.code + (now.detail ? " (" + now.detail + ")" : "");
    const code = document.createElement("code"); code.textContent = now.logs;
    more.replaceChildren(...(texts[now.code] ? [say(now.code), document.createElement("br")] : []), say("logs"), code); return;
  }
  text.textContent = say(now.step); setTimeout(look, 700);
}
look();
</script></body></html>
"""
