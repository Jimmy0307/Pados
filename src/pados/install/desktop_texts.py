# SPDX-License-Identifier: AGPL-3.0-only
"""What the launcher says, in English and Traditional Chinese."""
from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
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
    "place.question": (
        "PADOS found data in this folder that was not used here before:\n\n{home}\n\nIs this your own PADOS data, which you "
        "copied or moved here yourself?\n\nData of PADOS is like a program: whoever prepared it can take over your Windows account. PADOS cannot "
        "check this for you. Say Yes only if it is yours. With No, PADOS changes nothing and does not start.",
        "PADOS 在這個資料夾找到不是在這裡使用過的資料：\n\n{home}\n\n這是您自己複製或移動過來的 PADOS 資料嗎？\n\n"
        "PADOS 的資料和程式一樣：準備這份資料的人，可以控制您的 Windows 帳號，而 PADOS 無法替您檢查。只有確定是您自己的資料才選「是」。選「否」時，PADOS 不會更動任何內容，也不會啟動。"),
    "DATA_FROM_ANOTHER_PLACE": (
        "PADOS-Data beside this program was not used at this place before, so PADOS does not touch it.\n\nIf it is yours, open PADOS.exe in the "
        "folder of PADOS and answer the question there. To throw it away, delete the folder yourself.",
        "這個程式旁邊的 PADOS-Data 不是在這個位置使用過的資料，因此 PADOS 沒有更動它。\n\n如果是您自己的資料，請開啟 PADOS 資料夾中的 PADOS.exe，"
        "並回答畫面上的問題。如果不要這份資料，請自行刪除該資料夾。"),
    "FILE_IN_USE": (
        "Another program is using a file of the PADOS data. Nothing was deleted this time.\n\nFile: {detail}\n\nClose other programs, wait a "
        "minute and try again. If it happens again, restart the computer first.",
        "其他程式正在使用 PADOS 資料中的檔案，這次沒有刪除任何內容。\n\n檔案：{detail}\n\n請關閉其他程式，稍候一分鐘後再試一次。如果仍然發生，請先重新啟動電腦。"),
    "DATA_PARTLY_DELETED": (
        "Only a part of the PADOS data could be deleted, probably because another program began to use a file.\n\nStopped at: {detail}\n\nPADOS cannot "
        "be used with the rest. Close other programs or restart the computer, then do the same again: that deletes the rest.",
        "PADOS 的資料只刪除了一部分，可能是因為其他程式開始使用其中的檔案。\n\n停在：{detail}\n\nPADOS 已無法使用其餘的資料。請關閉其他程式或重新啟動電腦，"
        "再執行一次相同的動作，就會刪除其餘資料。"),
    "DATA_NOT_DELETED": (
        "Windows did not let PADOS delete its data. Nothing was deleted.\n\nFile: {detail}\n\nRestart the computer and try again. If it happens again, look for "
        "DATA_NOT_DELETED in the troubleshooting guide.",
        "Windows 不允許 PADOS 刪除它的資料，沒有刪除任何內容。\n\n檔案：{detail}\n\n請重新啟動電腦後再試一次。如果仍然發生，請參考疑難排解文件的 DATA_NOT_DELETED。"),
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
OF_DELETION = frozenset({"DATA_FROM_ANOTHER_PLACE", "FILE_IN_USE", "DATA_PARTLY_DELETED", "DATA_NOT_DELETED"})  # shown by delete-data, too
_BY_CODE = {"PADOS_BUSY": "BUSY", "DATABASE_IN_USE": "BUSY", "DATABASE_WORK_RUNS": "BUSY",
            **{code: code for code in OF_DELETION}}
_YES_NO, _INFORMATION, _QUESTION, _FOREGROUND, _YES = 0x04, 0x40, 0x20, 0x10000, 6
_WARNING, _NO_IS_DEFAULT = 0x30, 0x100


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


def ask_whose(home: Path) -> bool:
    """Is the data that came from another place that of the person? The safe answer is the one that a quick Enter gives."""
    language = _language()
    text = TEXTS["place.question"][language].format(home=home)
    return _box(text, _YES_NO | _WARNING | _NO_IS_DEFAULT) == _YES


def show(result: Mapping[str, Any]) -> None:
    text = TEXTS[_BY_CODE.get(str(result.get("code")), str(result["status"]))][_language()]
    values = {name: result.get(name) or "-" for name in ("address", "version", "home", "code", "detail")}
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
  left: [". These did not come along. Set up again what you need; the earlier files are in PADOS-Data, in the folder whose name begins with before-: ", "。以下項目沒有沿用，需要的請重新設定；原來的檔案在 PADOS-Data 中名稱以 before- 開頭的資料夾裡："],
  place: ["The data of PADOS is at a new place", "PADOS 的資料已移到新的位置"],
  projects: ["Links to other places in these projects were put aside. If they were packages (for example node_modules), install the packages again: ",
    "以下專案中指向其他位置的連結已移到一旁。如果它們是套件（例如 node_modules），請重新安裝套件："],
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
  DATA_FROM_ANOTHER_PLACE: ["The folder PADOS-Data was not used at this place before, so PADOS did not touch it. If it is yours, close this page, open PADOS.exe in the folder of PADOS and answer the question with Yes.",
    "PADOS-Data 不是在這個位置使用過的資料，因此 PADOS 沒有更動它。如果是您自己的資料，請關閉這個頁面，開啟 PADOS 資料夾中的 PADOS.exe，並對問題回答「是」。"],
  DATA_FOLDER_IS_A_LINK: ["PADOS-Data, or something in it, is a link to another place, or has a name that ends with a dot or a space. Nothing was changed. The brackets after the code name it. Remove it, or put the real folder there.",
    "PADOS-Data 或其中的項目是指向其他位置的連結，或名稱以句點或空格結尾。內容都沒有更動。代碼後面的括號會標示是哪一個。請移除它，或改放真正的資料夾。"],
  DATA_PATH_NOT_USABLE: ["Windows cannot use the path of something in PADOS-Data. It is too long or damaged, or it is a link that Linux (WSL) made; the brackets after the code name it. Nothing was changed. Shorten the names of its folders at the earlier place, delete the link, or check the disk, and copy the folder again.",
    "Windows 無法使用 PADOS-Data 中某個項目的路徑，可能太長、已損壞，或是由 Linux（WSL）建立的連結；代碼後面的括號會標示是哪一個。內容都沒有更動。請在原來的位置縮短資料夾名稱、刪除該連結，或檢查磁碟，然後重新複製。"],
  DATA_OF_OLDER_VERSION: ["This data has the format of an older version, and that version did not come with it. Nothing was converted. Choose PADOS again and answer Yes to the update; or stop, and move PADOS-Data back into the folder of the older version.",
    "這份資料是舊版本的格式，而舊版本沒有一起過來。資料沒有轉換。請再選擇一次 PADOS，並對更新回答「是」；或者把 PADOS-Data 移回舊版本的資料夾。"],
  DATA_WITH_UNFINISHED_UPDATE: ["An update was interrupted in this data, and only the place where it ran can finish it. Nothing was changed. Put the folder back there, start PADOS once, stop it, and carry it again.",
    "這份資料的更新曾被中斷，只有原來的位置能完成它。內容都沒有更動。請把資料夾放回原來的位置，啟動 PADOS 一次再停止，然後重新複製。"],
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
    if (!now.problem && !now.moved && !now.place) { text.textContent = say("ready"); location.replace(now.address); return; }
    const notes = [...(now.moved ? [say("moved") + now.moved.to + say("before") + now.moved.from] : []), ...(now.place && now.place.keys ? [say("keys")] : []),
      ...(now.place && now.place.left_out.length ? [say("place") + say("left") + now.place.left_out.join(", ")] : []),
      ...(now.place && now.place.projects ? [say("projects") + now.place.projects.join(", ")] : [])];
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
