/* SPDX-License-Identifier: AGPL-3.0-only */
/* install.txt (UTF-16), which the setup writes beside PADOS.exe: "home=..." names the data folder, and the last line is "complete=yes".
 * Without that line nobody can know which data folder is meant, and then PADOS must not start with the usual one. The registry has a
 * copy of the value. The portable version has neither install.txt nor uninstall.exe. */
#include "check.h"

#include <strsafe.h>

#define UNINSTALL L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall"

BOOL as_folder(const wchar_t *text, wchar_t *folder) {
    wchar_t full[MAX_PATH];
    DWORD length = GetFullPathNameW(text, MAX_PATH, full, NULL);
    if (length == 0 || length >= MAX_PATH) return FALSE;
    length = GetLongPathNameW(full, folder, MAX_PATH);
    if (length == 0 || length >= MAX_PATH - 1) return FALSE;
    return folder[length - 1] == L'\\' || SUCCEEDED(StringCchCatW(folder, MAX_PATH, L"\\"));
}

/* TRUE: complete. value (MAX_PATH) = the data folder as it is written there, or "". */
static BOOL read_record(const wchar_t *root, wchar_t *value) {
    static wchar_t text[4096];
    wchar_t path[MAX_PATH];
    DWORD size = 0;
    BOOL complete = FALSE;
    *value = 0;
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\install.txt", root))) return FALSE;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (!ReadFile(file, text, sizeof text - sizeof *text, &size, NULL)) size = 0;
    CloseHandle(file);
    text[size / sizeof *text] = 0;
    wchar_t *next = NULL;
    for (wchar_t *line = wcstok_s(text, L"\xFEFF\r\n", &next); line; line = wcstok_s(NULL, L"\xFEFF\r\n", &next)) {
        if (wcsncmp(line, L"home=", 5) == 0 && FAILED(StringCchCopyW(value, MAX_PATH, line + 5))) return FALSE;
        complete = wcscmp(line, L"complete=yes") == 0;
    }
    return complete;
}

static BOOL has(const wchar_t *root, const wchar_t *name) {
    wchar_t path[MAX_PATH];
    return SUCCEEDED(StringCchPrintfW(path, MAX_PATH, L"%s\\%s", root, name)) && GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

Problem check_record(const wchar_t *root) {
    wchar_t value[MAX_PATH];
    if (has(root, L"install.txt")) return read_record(root, value) ? SOUND : FILE_CONTENT;
    return has(root, L"uninstall.exe") ? FILE_MISSING : SOUND;
}

/* The entry in the list of programs whose InstallLocation is this folder. */
static BOOL registered_home(const wchar_t *root, wchar_t *value) {
    HKEY list;
    BOOL found = FALSE;
    wchar_t own[MAX_PATH];
    if (!as_folder(root, own) || RegOpenKeyExW(HKEY_CURRENT_USER, UNINSTALL, 0, KEY_READ, &list) != ERROR_SUCCESS) return FALSE;
    for (DWORD i = 0; !found; i++) {
        wchar_t name[256], place[MAX_PATH], folder[MAX_PATH];
        DWORD length = ARRAYSIZE(name), size = sizeof place;
        if (RegEnumKeyExW(list, i, name, &length, NULL, NULL, NULL, NULL) != ERROR_SUCCESS) break;
        if (RegGetValueW(list, name, L"InstallLocation", RRF_RT_REG_SZ, NULL, place, &size) != ERROR_SUCCESS) continue;
        if (!as_folder(place, folder) || _wcsicmp(folder, own) != 0) continue;
        size = MAX_PATH * sizeof *value;
        found = RegGetValueW(list, name, L"PadosHome", RRF_RT_REG_SZ, NULL, value, &size) == ERROR_SUCCESS;
    }
    RegCloseKey(list);
    return found;
}

/* The portable version keeps its data beside the program when its owner made this folder (src/pados/install/moved_home.py). */
static BOOL beside_program(const wchar_t *root, wchar_t *home, BOOL *link) {
    wchar_t path[MAX_PATH];
    WIN32_FIND_DATAW found;
    if (has(root, L"install.txt") || has(root, L"uninstall.exe")) return FALSE;
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\PADOS-Data", root))) return FALSE;
    HANDLE search = FindFirstFileW(path, &found);
    if (search == INVALID_HANDLE_VALUE) return FALSE;
    FindClose(search);
    *link = (found.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)
            && (found.dwReserved0 == IO_REPARSE_TAG_MOUNT_POINT || found.dwReserved0 == IO_REPARSE_TAG_SYMLINK);
    return (found.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) && as_folder(path, home);
}

/* The data folder, as pados.install.desktop finds it: the record, else PADOS_HOME, else PADOS-Data beside the program, else
 * %LOCALAPPDATA%\PADOS. */
BOOL find_home(const wchar_t *root, wchar_t *home) {
    wchar_t value[MAX_PATH], path[MAX_PATH];
    BOOL link = FALSE;
    if (check_record(root) == SOUND) read_record(root, value);
    else if (!registered_home(root, value)) return FALSE; /* nobody knows it */
    if (*value) return as_folder(value, home);
    DWORD length = GetEnvironmentVariableW(L"PADOS_HOME", value, MAX_PATH);
    if (length > 0 && length < MAX_PATH) return as_folder(value, home);
    if (beside_program(root, home, &link)) return !link; /* PADOS refuses a link there, so nothing of it runs in its target */
    length = GetEnvironmentVariableW(L"LOCALAPPDATA", value, MAX_PATH);
    return length > 0 && length < MAX_PATH && SUCCEEDED(StringCchPrintfW(path, MAX_PATH, L"%s\\PADOS", value)) && as_folder(path, home);
}
