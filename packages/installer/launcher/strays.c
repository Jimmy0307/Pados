/* SPDX-License-Identifier: AGPL-3.0-only */
/* Programs and libraries in the program folder that are not of PADOS. Windows looks for a DLL beside the program before it looks in
 * its own folder, so a version.dll beside python.exe would be loaded in place of the one of Windows. Other files are not judged. */
#include "check.h"

#include <string.h>
#include <strsafe.h>

/* What the setup makes; the folders with other names (a copy that a setup did not finish, *.old) are never used. */
static const wchar_t *const FOLDERS[] = {L"node", L"cli", L"package", L"postgres"};
static const wchar_t *const MADE_BY_THE_SETUP = L"uninstall.exe";

static BOOL is_native(const wchar_t *name) {
    static const wchar_t *const kinds[] = {L".exe", L".dll", L".pyd", L".node"};
    const wchar_t *kind = wcsrchr(name, L'.');
    for (size_t i = 0; kind && i < ARRAYSIZE(kinds); i++)
        if (_wcsicmp(kind, kinds[i]) == 0) return TRUE;
    return FALSE;
}

static BOOL is_listed(const wchar_t *file, const char *const *names, size_t count) {
    char name[4 * MAX_PATH];
    if (!WideCharToMultiByte(CP_UTF8, 0, file, -1, name, sizeof name, NULL, NULL)) return FALSE;
    for (char *at = name; *at; at++)
        if (*at == '\\') *at = '/';
    for (size_t i = 0; i < count; i++)
        if (_stricmp(name, names[i]) == 0) return TRUE;
    return FALSE;
}

/* folder: relative to the root, "" for the root itself, which is looked at without the folders in it. */
static Problem look(const wchar_t *root, const wchar_t *folder, const char *const *names, size_t count, wchar_t *file) {
    wchar_t path[MAX_PATH];
    WIN32_FIND_DATAW found;
    Problem problem = SOUND;
    const wchar_t *mark = *folder ? L"\\" : L"";
    StringCchCopyW(file, TEXT_MAX, folder);
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\%s%s*", root, folder, mark))) return PATH_TOO_LONG;
    HANDLE search = FindFirstFileExW(path, FindExInfoBasic, &found, FindExSearchNameMatch, NULL, FIND_FIRST_EX_LARGE_FETCH);
    if (search == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();
        return error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND ? SOUND : FILE_UNREADABLE;
    }
    do {
        wchar_t name[MAX_PATH];
        if (wcscmp(found.cFileName, L".") == 0 || wcscmp(found.cFileName, L"..") == 0) continue;
        if (FAILED(StringCchPrintfW(name, MAX_PATH, L"%s%s%s", folder, mark, found.cFileName))) {
            problem = PATH_TOO_LONG;
        } else if (found.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
            if (*folder) problem = look(root, name, names, count, file);
        } else if (is_native(name) && !is_listed(name, names, count) && _wcsicmp(name, MADE_BY_THE_SETUP) != 0) {
            StringCchCopyW(file, TEXT_MAX, name);
            problem = FILE_FOREIGN;
        }
    } while (problem == SOUND && FindNextFileW(search, &found));
    FindClose(search);
    return problem;
}

Finding find_stray(const wchar_t *root, const char *const *names, size_t count) {
    Finding finding = {SOUND, L""};
    finding.problem = look(root, L"", names, count, finding.file);
    for (size_t i = 0; finding.problem == SOUND && i < ARRAYSIZE(FOLDERS); i++)
        finding.problem = look(root, FOLDERS[i], names, count, finding.file);
    return finding;
}
