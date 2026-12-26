/* SPDX-License-Identifier: AGPL-3.0-only */
/* Before the uninstaller removes the first file: does another program use one, so that Windows would refuse to delete it? Then nothing is
 * removed, and PADOS still works. Looks only. A program can have a file open without letting others delete it, or it runs from the file or has
 * loaded it. A file that is only read into memory, or read by a virus scanner that allows a deletion, can be deleted. The same for the data:
 * src/pados/install/in_use.py. */
#include "check.h"

#include <stdlib.h>
#include <string.h>
#include <strsafe.h>

#define PAUSE 500

static int left; /* pauses, for all files together */

static HANDLE open_as_it_is(const wchar_t *path, DWORD access) {
    return CreateFileW(path, access, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
                       FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
}

static BOOL refused(const wchar_t *path, DWORD access) {
    HANDLE file = open_as_it_is(path, access);
    if (file == INVALID_HANDLE_VALUE) return GetLastError() == ERROR_SHARING_VIOLATION;
    CloseHandle(file);
    return FALSE;
}

static BOOL is_program(const wchar_t *path) {
    char head[2] = {0};
    DWORD got = 0;
    HANDLE file = open_as_it_is(path, GENERIC_READ);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    BOOL read = ReadFile(file, head, sizeof head, &got, NULL);
    CloseHandle(file);
    return read && got == sizeof head && head[0] == 'M' && head[1] == 'Z';
}

/* A loaded program: Windows opens it for a deletion and refuses only the deletion itself. It refuses to open it for writing. */
static BOOL used(const wchar_t *path, BOOL folder) {
    return refused(path, DELETE) || (!folder && refused(path, FILE_WRITE_DATA) && is_program(path));
}

static BOOL free_soon(const wchar_t *path, BOOL folder) {
    while (used(path, folder)) {
        if (left-- <= 0) return FALSE;
        Sleep(PAUSE);
    }
    return TRUE;
}

/* FALSE: held is the path that stays in use. What cannot be read here is left to the deletion, which names it. */
static BOOL look(const wchar_t *folder, wchar_t *held) {
    wchar_t path[MAX_PATH];
    WIN32_FIND_DATAW found;
    if (!free_soon(folder, TRUE)) return StringCchCopyW(held, MAX_PATH, folder), FALSE;
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\*", folder))) return TRUE;
    HANDLE search = FindFirstFileW(path, &found);
    if (search == INVALID_HANDLE_VALUE) return TRUE;
    BOOL good = TRUE;
    do {
        BOOL inner = (found.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0;
        if (wcscmp(found.cFileName, L".") == 0 || wcscmp(found.cFileName, L"..") == 0) continue;
        if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\%s", folder, found.cFileName))) continue;
        if (inner && !(found.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)) good = look(path, held);
        else if (!free_soon(path, inner)) good = (StringCchCopyW(held, MAX_PATH, path), FALSE);
    } while (good && FindNextFileW(search, &found));
    FindClose(search);
    return good;
}

/* The files beside the folders: only those of the list and the list itself. What the owner put there stays and is no obstacle. */
static BOOL look_beside(const wchar_t *root, wchar_t *held) {
    DWORD size = 0;
    char *text = read_list(root, &size), *next = NULL;
    BOOL good = SUCCEEDED(StringCchPrintfW(held, MAX_PATH, L"%s\\%s", root, LIST_NAME)) && free_soon(held, FALSE);
    for (char *line = text ? strtok_s(text, "\n", &next) : NULL; good && line; line = strtok_s(NULL, "\n", &next)) {
        wchar_t name[MAX_PATH];
        char *path = strchr(line, ' '); /* hash, size, kind, path; the other lines have fewer blanks */
        path = path ? strchr(path + 1, ' ') : NULL;
        if (!path || strchr(path, '/') || strchr(path, '\\') || !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path + 3, -1, name, MAX_PATH)) continue;
        good = FAILED(StringCchPrintfW(held, MAX_PATH, L"%s\\%s", root, name)) || free_soon(held, FALSE);
    }
    free(text);
    return good;
}

/* folder: only that one, without waiting (the setup then takes another). NULL: the whole program. */
BOOL nothing_used(const wchar_t *root, const wchar_t *folder, wchar_t *name) {
    static const wchar_t *const folders[] = {L"node", L"cli", L"package", L"postgres"};
    wchar_t held[MAX_PATH], path[MAX_PATH];
    BOOL good = TRUE;
    left = folder ? 0 : tries;
    for (size_t i = 0; good && i < (folder ? 1 : ARRAYSIZE(folders)); i++)
        good = FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\%s", root, folder ? folder : folders[i])) || look(path, held);
    if (good && !folder) good = look_beside(root, held);
    if (good) return TRUE;
    in_use = TRUE;
    StringCchCopyW(name, TEXT_MAX, held + wcslen(root) + 1);
    return FALSE;
}
