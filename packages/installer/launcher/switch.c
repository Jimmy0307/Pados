/* SPDX-License-Identifier: AGPL-3.0-only */
/* From the version before to the new one, and back. Nothing is deleted here: complete folders and files only get other names on the
 * same disk. setup.pending is on the disk before the first of them moves. It names everything that this very switch moves, so that
 * after a kill or a power failure the state of each one is known, and nothing that an earlier switch left is taken for the version
 * before:
 *   pados-switch 1
 *   new-xxxxxxxx                  the checked copy of the new version
 *   +node  or  -node              in the version before there was one (it waits as node.old), or there was none
 *   end
 */
#include "check.h"

#include <stdlib.h>
#include <string.h>
#include <strsafe.h>

#define PENDING L"setup.pending"
#define FIRST "pados-switch 1"
#define MOST 64
#define TRIES 20
#define PAUSE 500
int tries = TRIES;
BOOL in_use;
#ifndef STEP
#define STEP() ((void)0) /* a test puts a kill here */
#endif

typedef struct {
    wchar_t name[MAX_PATH];
    BOOL before;
} Item;

typedef struct {
    const wchar_t *root;
    wchar_t folder[MAX_PATH]; /* new-xxxxxxxx */
    Item items[MOST];
    int count;
    wchar_t *stuck; /* TEXT_MAX: what could not be moved */
} Switch;

static BOOL join(wchar_t *path, const wchar_t *root, const wchar_t *folder, const wchar_t *name, const wchar_t *end) {
    return SUCCEEDED(StringCchPrintfW(path, MAX_PATH, L"%s\\%s%s%s%s", root, folder, *folder ? L"\\" : L"", name, end));
}

static BOOL there(const wchar_t *path) {
    return GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

/* A virus scanner can hold a file of the folder for a moment. */
static BOOL rename_soon(const wchar_t *from, const wchar_t *to, DWORD more) {
    for (int i = 0; i < tries; i++) {
        if (i) Sleep(PAUSE);
        if (MoveFileExW(from, to, MOVEFILE_WRITE_THROUGH | more)) {
            STEP();
            return TRUE;
        }
    }
    in_use |= GetLastError() == ERROR_ACCESS_DENIED || GetLastError() == ERROR_SHARING_VIOLATION; /* a folder with an open file: the first */
    return FALSE;
}

static BOOL stuck(Switch *work, const wchar_t *name) {
    StringCchCopyW(work->stuck, TEXT_MAX, name);
    return FALSE;
}

static BOOL move(const wchar_t *from, const wchar_t *to) {
    return rename_soon(from, to, 0);
}

static BOOL number_of(const wchar_t *path, BY_HANDLE_FILE_INFORMATION *about) {
    HANDLE file = CreateFileW(path, 0, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    BOOL good = GetFileInformationByHandle(file, about);
    CloseHandle(file);
    return good;
}

/* Two names of one file: exchange() stopped between its two steps. */
static BOOL same_file(const wchar_t *one, const wchar_t *other) {
    BY_HANDLE_FILE_INFORMATION a, b;
    return number_of(one, &a) && number_of(other, &b) && a.dwVolumeSerialNumber == b.dwVolumeSerialNumber
           && a.nFileIndexHigh == b.nFileIndexHigh && a.nFileIndexLow == b.nFileIndexLow;
}

/* place -> aside, then from -> place. A file gets a second name first and is then replaced in one step, so that PADOS.exe, which the
 * entries in the Start menu name, is there at every moment. */
static BOOL exchange(const wchar_t *place, const wchar_t *aside, const wchar_t *from) {
    DWORD kind = GetFileAttributesW(place);
    if (kind != INVALID_FILE_ATTRIBUTES && !(kind & FILE_ATTRIBUTE_DIRECTORY) && (there(aside) || CreateHardLinkW(aside, place, NULL))) {
        STEP();
        return rename_soon(from, place, MOVEFILE_REPLACE_EXISTING);
    }
    return (!there(place) || move(place, aside)) && move(from, place);
}

/* ---- setup.pending -------------------------------------------------------------------------------------------------- */

static BOOL write_pending(const Switch *work) {
    char text[MOST * (MAX_PATH + 2) + 512];
    wchar_t path[MAX_PATH];
    DWORD done = 0;
    size_t length;
    if (FAILED(StringCchPrintfA(text, sizeof text, FIRST "\n%ls\n", work->folder))) return FALSE;
    for (int i = 0; i < work->count; i++) {
        char line[MAX_PATH + 2];
        if (FAILED(StringCchPrintfA(line, sizeof line, "%c%ls\n", work->items[i].before ? '+' : '-', work->items[i].name))) return FALSE;
        if (FAILED(StringCchCatA(text, sizeof text, line))) return FALSE;
    }
    if (FAILED(StringCchCatA(text, sizeof text, "end\n")) || FAILED(StringCchLengthA(text, sizeof text, &length))) return FALSE;
    if (!join(path, work->root, L"", PENDING, L"")) return FALSE;
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_FLAG_WRITE_THROUGH, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    BOOL good = WriteFile(file, text, (DWORD)length, &done, NULL) && done == length && FlushFileBuffers(file);
    CloseHandle(file);
    return good;
}

static BOOL is_plain(const char *name) {
    return *name && strcmp(name, ".") != 0 && strcmp(name, "..") != 0 && !strpbrk(name, "\\/:*?\"<>|") && strlen(name) < MAX_PATH;
}

/* FALSE: it is not complete, so no folder was moved yet. */
static BOOL read_pending(Switch *work, char *text) {
    char *next = NULL, *line = strtok_s(text, "\r\n", &next);
    if (!line || strcmp(line, FIRST) != 0 || !(line = strtok_s(NULL, "\r\n", &next))) return FALSE;
    if (!is_plain(line) || strncmp(line, "new-", 4) != 0) return FALSE;
    StringCchPrintfW(work->folder, MAX_PATH, L"%S", line);
    while ((line = strtok_s(NULL, "\r\n", &next)) != NULL) {
        if (strcmp(line, "end") == 0) return TRUE;
        if (work->count == MOST || (*line != '+' && *line != '-') || !is_plain(line + 1)) return FALSE;
        work->items[work->count].before = *line == '+';
        StringCchPrintfW(work->items[work->count++].name, MAX_PATH, L"%S", line + 1);
    }
    return FALSE;
}

/* An interrupted setup of the first builds wrote no names: only its complete old folders can be recognised. */
static void without_names(Switch *work) {
    static const wchar_t *const folders[] = {L"node", L"cli", L"package", L"postgres"};
    StringCchCopyW(work->folder, MAX_PATH, L"new-undone00");
    for (work->count = 0; work->count < (int)ARRAYSIZE(folders); work->count++) {
        work->items[work->count].before = TRUE;
        StringCchCopyW(work->items[work->count].name, MAX_PATH, folders[work->count]);
    }
}

static BOOL load(Switch *work, const wchar_t *path) {
    static char text[MOST * (MAX_PATH + 2) + 512];
    DWORD size = 0;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    BOOL good = ReadFile(file, text, sizeof text - 1, &size, NULL);
    CloseHandle(file);
    text[size] = 0;
    if (good && !read_pending(work, text)) without_names(work);
    return good;
}

/* ---- back ------------------------------------------------------------------------------------------------------------ */

static BOOL put_back(Switch *work, const Item *item) {
    wchar_t place[MAX_PATH], old[MAX_PATH], copy[MAX_PATH];
    if (!join(place, work->root, L"", item->name, L"") || !join(old, work->root, L"", item->name, L".old")
        || !join(copy, work->root, work->folder, item->name, L""))
        return stuck(work, item->name);
    if (item->before && !there(old)) return TRUE; /* it was not moved yet, or it is back already */
    if (item->before && same_file(old, place)) return DeleteFileW(old) || stuck(work, item->name); /* only its second name */
    if (item->before) return exchange(place, copy, old) || stuck(work, item->name);
    return !there(place) || there(copy) || move(place, copy) || stuck(work, item->name);
}

BOOL undo_switch(const wchar_t *root, wchar_t *name) {
    static Switch work;
    wchar_t path[MAX_PATH], folder[MAX_PATH];
    BOOL good = TRUE;
    ZeroMemory(&work, sizeof work);
    work.root = root;
    work.stuck = name;
    if (!join(path, root, L"", PENDING, L"")) return stuck(&work, PENDING);
    if (!there(path)) return TRUE;
    if (!load(&work, path) || !join(folder, root, L"", work.folder, L"")) return stuck(&work, PENDING);
    CreateDirectoryW(folder, NULL);
    for (int i = work.count - 1; i >= 0 && good; i--) good = put_back(&work, &work.items[i]);
    if (!good) return FALSE;
    RemoveDirectoryW(folder); /* only when it is empty */
    return DeleteFileW(path) || stuck(&work, PENDING);
}

BOOL switch_waits(const wchar_t *root) {
    wchar_t path[MAX_PATH];
    return join(path, root, L"", PENDING, L"") && there(path);
}

/* ---- forth ----------------------------------------------------------------------------------------------------------- */

static BOOL list_items(Switch *work) {
    wchar_t path[MAX_PATH];
    WIN32_FIND_DATAW found;
    if (!join(path, work->root, work->folder, L"*", L"")) return stuck(work, work->folder);
    HANDLE search = FindFirstFileW(path, &found);
    if (search == INVALID_HANDLE_VALUE) return stuck(work, work->folder);
    BOOL good = TRUE;
    do {
        if (wcscmp(found.cFileName, L".") == 0 || wcscmp(found.cFileName, L"..") == 0) continue;
        good = work->count < MOST && join(path, work->root, L"", found.cFileName, L"");
        if (!good) break;
        work->items[work->count].before = there(path);
        StringCchCopyW(work->items[work->count++].name, MAX_PATH, found.cFileName);
    } while (FindNextFileW(search, &found));
    good = good && GetLastError() == ERROR_NO_MORE_FILES && work->count > 0;
    FindClose(search);
    return good || stuck(work, work->folder);
}

/* What an earlier, finished switch could not delete completely must never look like the version before. */
static BOOL put_leftovers_aside(Switch *work) {
    wchar_t folder[32] = L"", path[MAX_PATH], to[MAX_PATH];
    for (int i = 0; i < work->count; i++) {
        if (!join(path, work->root, L"", work->items[i].name, L".old")) return stuck(work, work->items[i].name);
        if (!there(path)) continue;
        for (DWORD number = GetTickCount(); !*folder; number++) {
            StringCchPrintfW(folder, ARRAYSIZE(folder), L"old-%08lx", number);
            if (join(to, work->root, L"", folder, L"") && CreateDirectoryW(to, NULL)) break;
            if (GetLastError() != ERROR_ALREADY_EXISTS) return stuck(work, folder);
            *folder = 0;
        }
        if (!join(to, work->root, folder, work->items[i].name, L"") || !move(path, to)) return stuck(work, path + wcslen(work->root) + 1);
    }
    return TRUE;
}

static BOOL bring_in(Switch *work, const Item *item) {
    wchar_t place[MAX_PATH], old[MAX_PATH], copy[MAX_PATH];
    if (!join(place, work->root, L"", item->name, L"") || !join(old, work->root, L"", item->name, L".old")
        || !join(copy, work->root, work->folder, item->name, L""))
        return stuck(work, item->name);
    return (item->before ? exchange(place, old, copy) : move(copy, place)) || stuck(work, item->name);
}

/* A program or library beside PADOS.exe that is not of PADOS gets a name with which nothing loads it. */
static BOOL rename_stray(const wchar_t *root, const wchar_t *name) {
    wchar_t from[MAX_PATH], to[MAX_PATH], end[32];
    if (wcschr(name, L'\\') || !join(from, root, L"", name, L"")) return FALSE;
    for (int i = 1; i < 1000; i++) {
        StringCchPrintfW(end, ARRAYSIZE(end), i == 1 ? L".not-of-pados" : L".not-of-pados-%d", i);
        if (!join(to, root, L"", name, end)) return FALSE;
        if (MoveFileExW(from, to, MOVEFILE_WRITE_THROUGH)) return TRUE;
        if (GetLastError() != ERROR_ALREADY_EXISTS) return FALSE;
    }
    return FALSE;
}

static BOOL whole(Switch *work) {
    for (int i = 0; i < 100; i++) {
        static Finding found;
        found = check_program(work->root, FALSE);
        if (found.problem == SOUND) return TRUE;
        in_use |= found.problem == FILE_BUSY;
        if (found.problem != FILE_FOREIGN || !rename_stray(work->root, found.file)) return stuck(work, found.file);
    }
    return FALSE;
}

Switched make_switch(const wchar_t *root, const wchar_t *folder, wchar_t *name) {
    static Switch work;
    wchar_t back[TEXT_MAX];
    BOOL good = TRUE;
    ZeroMemory(&work, sizeof work);
    work.root = root;
    work.stuck = name;
    StringCchCopyW(work.folder, MAX_PATH, folder);
    if (switch_waits(root)) { /* undo comes first */
        stuck(&work, PENDING);
        return NOT_SWITCHED;
    }
    if (!list_items(&work) || !put_leftovers_aside(&work)) return NOT_SWITCHED;
    if (!write_pending(&work)) good = stuck(&work, PENDING);
    STEP();
    for (int i = 0; i < work.count && good; i++) good = bring_in(&work, &work.items[i]);
    if (good && whole(&work)) return SWITCHED;
    BOOL because = in_use; /* not of a failure on the way back */
    Switched result = undo_switch(root, back) ? NOT_SWITCHED : HALF_SWITCHED;
    in_use = because;
    return result;
}
