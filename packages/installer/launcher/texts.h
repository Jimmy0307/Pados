/* SPDX-License-Identifier: AGPL-3.0-only */
/* What the start program says. UTF-8 source (cl /utf-8). %1 = the file or the number, %2 = what is wrong. */
#pragma once

typedef struct {
    const wchar_t *english, *chinese;
} Said;

static const Said SAY_DAMAGED = {
    L"PADOS did not start, because a file of the program is damaged.\n\nFile: %1\nProblem: %2\n\nYour data is not affected. To repair PADOS, "
    L"run its setup program again. With the portable version, unpack the ZIP into a new folder.",
    L"PADOS 沒有啟動，因為程式檔案已損壞。\n\n檔案：%1\n問題：%2\n\n您的資料沒有受到影響。修復方式：重新執行 PADOS 安裝程式；免安裝版請把 ZIP 解壓縮到新的資料夾。"};
static const Said SAY_DAMAGED_STOPPED = {
    L"PADOS is stopped now. A file of the program is damaged, so PADOS cannot start again until it is repaired.\n\nFile: %1\nProblem: %2\n\n"
    L"Your data is not affected. To repair PADOS, run its setup program again. With the portable version, unpack the ZIP into a new folder.",
    L"PADOS 已停止。程式檔案已損壞，修復之前無法再啟動。\n\n檔案：%1\n問題：%2\n\n您的資料沒有受到影響。修復方式：重新執行 PADOS 安裝程式；免安裝版請把 ZIP 解壓縮到新的資料夾。"};
static const Said SAY_IN_USE = {
    L"PADOS did not start, because another program is using one of its files.\n\nFile: %1\n\nWait a minute and choose PADOS again. If it happens "
    L"again, restart the computer. Your data is not affected.",
    L"PADOS 沒有啟動，因為其他程式正在使用它的檔案。\n\n檔案：%1\n\n請稍候一分鐘，再次選擇 PADOS。如果仍然發生，請重新啟動電腦。您的資料沒有受到影響。"};
static const Said SAY_IN_USE_STATUS = {
    L"PADOS cannot say now whether it runs, because another program is using one of its files.\n\nFile: %1\n\nWait a minute and try again. If it "
    L"happens again, restart the computer. Your data is not affected.",
    L"目前無法確認 PADOS 是否正在執行，因為其他程式正在使用它的檔案。\n\n檔案：%1\n\n請稍候一分鐘再試一次。如果仍然發生，請重新啟動電腦。您的資料沒有受到影響。"};
static const Said SAY_IN_USE_STOPPED = {
    L"PADOS is stopped now. Another program is using one of its files.\n\nFile: %1\n\nWait a minute before you start PADOS again. If it does "
    L"not start then, restart the computer. Your data is not affected.",
    L"PADOS 已停止。其他程式正在使用它的檔案。\n\n檔案：%1\n\n請稍候一分鐘再啟動 PADOS。如果無法啟動，請重新啟動電腦。您的資料沒有受到影響。"};
static const Said SAY_AT_WORK = {
    L"PADOS is at work with an update, a backup or another command, so it was not stopped. Nothing was done.\n\nWait until it has finished, "
    L"then try again. Something is wrong with %1 in the program folder: run the PADOS setup program after that to repair it.",
    L"PADOS 正在執行更新、備份或其他指令，因此沒有停止，也沒有做任何更改。\n\n請等它完成後再試一次。程式資料夾中的 %1 有問題，之後請重新執行 PADOS 安裝程式來修復。"};
static const Said SAY_NOT_STOPPED = {
    L"Something is wrong with %1 in the program folder, and PADOS could not be stopped completely.\n\nStill running: %2\n\nRestart the computer without starting PADOS, then run the "
    L"PADOS setup program again to repair it. Your data is not affected.",
    L"程式資料夾中的 %1 有問題，而且 PADOS 無法完全停止。\n\n仍在執行：%2\n\n請重新啟動電腦（不要啟動 PADOS），再重新執行 PADOS 安裝程式來修復。您的資料沒有受到影響。"};
static const Said SAY_WINDOWS = {
    L"PADOS did not start, because this Windows does not have a part that it needs.\n\nPart: %1\n\nInstall the Windows updates, then try again.",
    L"PADOS 沒有啟動，因為這部電腦的 Windows 缺少必要的元件。\n\n元件：%1\n\n請先安裝 Windows 更新，再試一次。"};
static const Said SAY_LONG = {
    L"PADOS did not start, because its folder has too long a name for Windows.\n\nFile: %1\n\nMove or install PADOS to a folder with a shorter path.",
    L"PADOS 沒有啟動，因為資料夾路徑太長，超過 Windows 的限制。\n\n檔案：%1\n\n請把 PADOS 移動或安裝到路徑較短的資料夾。"};
static const Said SAY_NOT_STARTED = {
    L"A program of PADOS could not run (Windows error %1).\n\nTry again. If it happens again, run the PADOS setup program again. Your data is not affected.",
    L"PADOS 的程式無法執行（Windows 錯誤 %1）。\n\n請再試一次。如果仍然發生，請重新執行 PADOS 安裝程式。您的資料沒有受到影響。"};
static const Said SAY_TIMED_OUT = {
    L"PADOS did not answer within %1 seconds, so this step was ended.\n\nTry again, or restart the computer.",
    L"PADOS 在 %1 秒內沒有回應，因此已結束這個步驟。\n\n請再試一次，或重新啟動電腦。"};
static const Said SAY_BUSY = {
    L"The PADOS setup program is working on this installation. Wait until it has finished, then try again.",
    L"PADOS 安裝程式正在處理這份安裝。請等它完成後再試一次。"};
static const Said SAY_HELD = {
    L"PADOS did not start. An interrupted setup is still finishing, or another program uses %1 in the program folder, or it is not a file of "
    L"PADOS.\n\nWait a minute and try again. If it happens again, restart the computer, then delete %1. Your data is not affected.",
    L"PADOS 沒有啟動。可能是先前中斷的安裝仍在收尾，或其他程式正在使用程式資料夾中的 %1，或它不是 PADOS 的檔案。\n\n請稍候一分鐘再試一次。如果仍然發生，請重新啟動電腦，然後刪除 %1。您的資料沒有受到影響。"};
static const Said SAY_HELD_STOPPED = {
    L"PADOS is stopped now. It cannot start again yet: another program uses %1 in the program folder, or it is not a file of PADOS.\n\n"
    L"Restart the computer, then delete %1. Your data is not affected.",
    L"PADOS 已停止，但目前無法再啟動：其他程式正在使用程式資料夾中的 %1，或它不是 PADOS 的檔案。\n\n請重新啟動電腦，然後刪除 %1。您的資料沒有受到影響。"};

/* In the order of Problem in check.h. */
static const Said SAY_PROBLEM[] = {
    {L"", L""},
    {L"the list of the program files is missing or damaged", L"程式檔案清單遺失或損壞"},
    {L"the file is missing", L"檔案遺失"},
    {L"the file does not have its full size", L"檔案大小不正確"},
    {L"the file is not for 64-bit Windows", L"檔案不是 64 位元 Windows 的版本"},
    {L"the content of the file was changed", L"檔案內容已改變"},
    {L"the file cannot be read", L"無法讀取檔案"},
    {L"a part of Windows is missing", L"缺少 Windows 元件"},
    {L"the path is too long", L"路徑太長"},
    {L"this file does not belong to PADOS", L"這個檔案不屬於 PADOS"},
    {L"another program is using the file", L"其他程式正在使用這個檔案"},
};
