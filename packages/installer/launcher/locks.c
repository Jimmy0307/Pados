/* SPDX-License-Identifier: AGPL-3.0-only */
/* setup.lock belongs to the setup program and goes away with it. Its child that moves the folders can live longer: when only the setup
 * is ended, the move goes on. So whoever moves folders (switch, undo, links, and a start that undoes) has setup.switch open for itself
 * as long as it works. Windows deletes the file with its last handle, however that process ends. */
#include "check.h"

#include <strsafe.h>
#include <tlhelp32.h>

#define LOCK_SECONDS 30
#define PAUSE 250

static BOOL path_of(wchar_t *path, const wchar_t *root) {
    return SUCCEEDED(StringCchPrintfW(path, MAX_PATH, L"%s\\setup.switch", root));
}

/* A folder with this name cannot be open as the lock, so nobody moves anything. */
BOOL folders_locked(const wchar_t *root) {
    wchar_t path[MAX_PATH];
    return path_of(path, root) && !(GetFileAttributesW(path) & FILE_ATTRIBUTE_DIRECTORY); /* that bit is set, too, when there is nothing */
}

/* One try. Opened for this process alone, and gone when it is closed. */
HANDLE take_file(const wchar_t *path) {
    DWORD what = GetFileAttributesW(path);
    if (what != INVALID_FILE_ATTRIBUTES && (what & FILE_ATTRIBUTE_READONLY) && !(what & FILE_ATTRIBUTE_DIRECTORY))
        SetFileAttributesW(path, FILE_ATTRIBUTE_NORMAL); /* Windows deletes no read-only file */
    return CreateFileW(path, GENERIC_WRITE | DELETE, 0, NULL, OPEN_ALWAYS, FILE_FLAG_DELETE_ON_CLOSE | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
}

HANDLE lock_folders(const wchar_t *root) {
    wchar_t path[MAX_PATH];
    if (!path_of(path, root)) return INVALID_HANDLE_VALUE;
    for (ULONGLONG end = GetTickCount64() + LOCK_SECONDS * 1000;; Sleep(PAUSE)) {
        HANDLE file = take_file(path);
        DWORD what = GetFileAttributesW(path);
        BOOL folder = what != INVALID_FILE_ATTRIBUTES && (what & FILE_ATTRIBUTE_DIRECTORY); /* waiting does not change that */
        if (file != INVALID_HANDLE_VALUE || folder || GetTickCount64() > end) return file;
    }
}

static DWORD parent_of(DWORD id) {
    PROCESSENTRY32W entry = {sizeof entry};
    DWORD parent = 0;
    HANDLE all = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (all == INVALID_HANDLE_VALUE) return 0;
    for (BOOL more = Process32FirstW(all, &entry); more && !parent; more = Process32NextW(all, &entry))
        if (entry.th32ProcessID == id) parent = entry.th32ParentProcessID;
    CloseHandle(all);
    return parent;
}

/* Asked after lock_folders(): a setup that ended before that was not seen by the next one, which may be at work already. */
BOOL caller_lives(void) {
    FILETIME born, own, unused[3];
    HANDLE caller = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, parent_of(GetCurrentProcessId()));
    if (!caller) return FALSE;
    BOOL good = WaitForSingleObject(caller, 0) == WAIT_TIMEOUT && GetProcessTimes(caller, &born, &unused[0], &unused[1], &unused[2])
                && GetProcessTimes(GetCurrentProcess(), &own, &unused[0], &unused[1], &unused[2])
                && CompareFileTime(&born, &own) <= 0; /* not another program that got its number */
    CloseHandle(caller);
    return good;
}
