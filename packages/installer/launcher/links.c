/* SPDX-License-Identifier: AGPL-3.0-only */
/* RMDir /r of the setup goes into a junction and deletes the files of its target. So before it, junctions and symbolic links in the
 * folders of PADOS are taken away themselves; what they point to is not touched. The same before the setup unpacks into a folder that an
 * earlier setup left: File /r would write through a junction in it. */
#include "check.h"

#include <string.h>
#include <strsafe.h>

static BOOL is_link(const WIN32_FIND_DATAW *found) {
    /* Not every reparse point is a link: files in a cloud folder are reparse points, too. */
    return (found->dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) && IsReparseTagNameSurrogate(found->dwReserved0);
}

static BOOL take_away(const wchar_t *path, const WIN32_FIND_DATAW *found) {
    if (found->dwFileAttributes & FILE_ATTRIBUTE_READONLY) SetFileAttributesW(path, found->dwFileAttributes & ~FILE_ATTRIBUTE_READONLY);
    return found->dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY ? RemoveDirectoryW(path) : DeleteFileW(path);
}

static BOOL look(const wchar_t *pattern, const wchar_t *folder, wchar_t *name) {
    WIN32_FIND_DATAW found;
    HANDLE search = FindFirstFileW(pattern, &found);
    if (search == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();
        if (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND) return TRUE;
        StringCchCopyW(name, TEXT_MAX, folder);
        return FALSE;
    }
    BOOL good = TRUE;
    do {
        wchar_t path[MAX_PATH], inner[MAX_PATH];
        if (wcscmp(found.cFileName, L".") == 0 || wcscmp(found.cFileName, L"..") == 0) continue;
        good = SUCCEEDED(StringCchPrintfW(path, MAX_PATH, L"%s\\%s", folder, found.cFileName));
        if (good && is_link(&found)) {
            good = take_away(path, &found);
        } else if (good && (found.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) {
            good = SUCCEEDED(StringCchPrintfW(inner, MAX_PATH, L"%s\\*", path));
            if (good && !look(inner, path, name)) {
                FindClose(search);
                return FALSE;
            }
        }
        if (!good) StringCchCopyW(name, TEXT_MAX, found.cFileName);
    } while (good && FindNextFileW(search, &found));
    if (good && GetLastError() != ERROR_NO_MORE_FILES) {
        StringCchCopyW(name, TEXT_MAX, folder);
        good = FALSE;
    }
    FindClose(search);
    return good;
}

static BOOL clear(const wchar_t *root, const wchar_t *folder, wchar_t *name) {
    wchar_t path[MAX_PATH], inner[MAX_PATH];
    WIN32_FIND_DATAW found;
    StringCchCopyW(name, TEXT_MAX, folder);
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\%s", root, folder)) || FAILED(StringCchPrintfW(inner, MAX_PATH, L"%s\\*", path)))
        return FALSE;
    HANDLE search = FindFirstFileW(path, &found);
    if (search == INVALID_HANDLE_VALUE) return TRUE;
    FindClose(search);
    return is_link(&found) ? take_away(path, &found) : look(inner, path, name);
}

BOOL remove_links(const wchar_t *root, const wchar_t *folder, wchar_t *name) {
    static const wchar_t *const folders[] = {L"node", L"cli", L"package", L"postgres", L"node.old", L"cli.old", L"package.old", L"postgres.old"};
    if (folder) return clear(root, folder, name);
    for (size_t i = 0; i < ARRAYSIZE(folders); i++)
        if (!clear(root, folders[i], name)) return FALSE;
    return TRUE;
}
