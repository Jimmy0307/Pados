/* SPDX-License-Identifier: AGPL-3.0-only */
/* See check.h. pados-files.txt, written by packages/installer/file_list.py, is UTF-8 with these lines:
 *   pados-files 1
 *   system <dll>                      a DLL of Windows that a program of PADOS names
 *   <sha256> <size> <x|-> <path>      x = a native 64-bit file; the path is relative, with '/'
 *   end <sha256 of all lines before>
 * That every DLL a native file imports is in the list was proved when the list was made, so equal files imply it here. */
#include "check.h"

#include <bcrypt.h>
#include <stdlib.h>
#include <string.h>
#include <strsafe.h>

#define LIST_LIMIT (64u * 1024 * 1024)
#define CHUNK (1u << 20)
#define MAX_THREADS 8
#define HASH_TEXT 64
#define CHECK_SECONDS 600u /* a disk that does not answer must not keep a person waiting without an end */
#define PAUSE 500

typedef struct {
    const char *hash, *path;
    unsigned long long size;
    BOOL native;
} Entry;

typedef struct {
    const wchar_t *root;
    Entry *entries;
    LONG count;
    BOOL flush;
    volatile LONG next, damaged; /* damaged = the lowest index with a problem */
    BOOL abandoned;
    CRITICAL_SECTION lock;
    Finding finding;
} Work;

const char *problem_name(Problem problem) {
    static const char *const names[] = {"SOUND", "FILE_LIST_DAMAGED", "FILE_MISSING", "FILE_WRONG_SIZE", "FILE_NOT_64_BIT", "FILE_CHANGED",
                                        "FILE_UNREADABLE", "WINDOWS_PART_MISSING", "PATH_TOO_LONG", "FILE_NOT_OF_PADOS", "FILE_IN_USE"};
    return names[problem];
}

static BOOL finish_hash(BCRYPT_HASH_HANDLE hash, char *text) {
    static const char digits[] = "0123456789abcdef";
    unsigned char raw[32];
    if (BCryptFinishHash(hash, raw, sizeof raw, 0) != 0) return FALSE;
    for (int i = 0; i < 32; i++) {
        text[2 * i] = digits[raw[i] >> 4];
        text[2 * i + 1] = digits[raw[i] & 15];
    }
    return TRUE;
}

static BOOL hash_bytes(const char *data, DWORD size, char *text) {
    BCRYPT_HASH_HANDLE hash = NULL;
    BOOL good = BCryptCreateHash(BCRYPT_SHA256_ALG_HANDLE, &hash, NULL, 0, NULL, 0, 0) == 0
                && BCryptHashData(hash, (PUCHAR)data, size, 0) == 0 && finish_hash(hash, text);
    if (hash) BCryptDestroyHash(hash);
    return good;
}

static HANDLE open_file(const wchar_t *path, BOOL write) {
    return CreateFileW(path, write ? GENERIC_READ | GENERIC_WRITE : GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, NULL);
}

/* Windows itself and virus scanners read a file that was just written, and nobody else may write it meanwhile. */
static HANDLE open_soon(const wchar_t *path, BOOL write) {
    HANDLE file = open_file(path, write);
    for (int i = 1; i < tries && file == INVALID_HANDLE_VALUE && GetLastError() == ERROR_SHARING_VIOLATION; i++) {
        Sleep(PAUSE);
        file = open_file(path, write);
    }
    return file;
}

static BOOL hash_file(HANDLE file, unsigned char *buffer, char *text) {
    BCRYPT_HASH_HANDLE hash = NULL;
    DWORD got = 0;
    BOOL good = BCryptCreateHash(BCRYPT_SHA256_ALG_HANDLE, &hash, NULL, 0, NULL, 0, 0) == 0;
    while (good && (good = ReadFile(file, buffer, CHUNK, &got, NULL)) != FALSE && got > 0)
        good = BCryptHashData(hash, buffer, got, 0) == 0;
    good = good && finish_hash(hash, text);
    if (hash) BCryptDestroyHash(hash);
    return good;
}

/* For the message only: is this a whole header of a program that is not for 64-bit Windows? */
static BOOL other_machine(HANDLE file) {
    unsigned char head[4096];
    LARGE_INTEGER start = {0};
    DWORD got = 0, at;
    if (!SetFilePointerEx(file, start, NULL, FILE_BEGIN) || !ReadFile(file, head, sizeof head, &got, NULL)) return FALSE;
    if (got < 64 || head[0] != 'M' || head[1] != 'Z') return FALSE;
    memcpy(&at, head + 60, sizeof at);
    if (at > got - 6 || memcmp(head + at, "PE\0\0", 4) != 0) return FALSE;
    return (head[at + 4] | head[at + 5] << 8) != IMAGE_FILE_MACHINE_AMD64;
}

static Problem compare(HANDLE file, const Entry *entry, unsigned char *buffer) {
    LARGE_INTEGER size;
    char text[HASH_TEXT];
    if (!GetFileSizeEx(file, &size)) return FILE_UNREADABLE;
    if (entry->native && other_machine(file)) return FILE_MACHINE;
    if ((unsigned long long)size.QuadPart != entry->size) return FILE_SIZE;
    LARGE_INTEGER start = {0};
    if (!SetFilePointerEx(file, start, NULL, FILE_BEGIN) || !hash_file(file, buffer, text)) return FILE_UNREADABLE;
    return memcmp(text, entry->hash, HASH_TEXT) == 0 ? SOUND : FILE_CONTENT;
}

static Problem check_entry(const Work *work, const Entry *entry, unsigned char *buffer, wchar_t *name) {
    wchar_t path[MAX_PATH];
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, entry->path, -1, name, TEXT_MAX)) {
        StringCchCopyW(name, TEXT_MAX, LIST_NAME); /* what a conversion that failed leaves there is no text */
        return LIST_DAMAGED;
    }
    for (wchar_t *at = name; *at; at++)
        if (*at == L'/') *at = L'\\';
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\%s", work->root, name))) return PATH_TOO_LONG;
    HANDLE file = open_soon(path, work->flush);
    if (file == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();
        if (error == ERROR_SHARING_VIOLATION) return FILE_BUSY;
        return error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND ? FILE_MISSING : FILE_UNREADABLE;
    }
    Problem problem = compare(file, entry, buffer);
    if (problem == SOUND && work->flush && !FlushFileBuffers(file)) problem = FILE_UNREADABLE;
    CloseHandle(file);
    return problem;
}

static void report(Work *work, LONG index, Problem problem, const wchar_t *name) {
    EnterCriticalSection(&work->lock);
    if (index < work->damaged) {
        work->damaged = index;
        work->finding.problem = problem;
        StringCchCopyW(work->finding.file, TEXT_MAX, name);
    }
    LeaveCriticalSection(&work->lock);
}

static DWORD WINAPI check_some(void *argument) {
    Work *work = argument;
    unsigned char *buffer = malloc(CHUNK);
    wchar_t name[TEXT_MAX];
    if (!buffer) return 1;
    for (LONG index; (index = InterlockedIncrement(&work->next) - 1) < work->damaged && index < work->count;) {
        Problem problem = check_entry(work, &work->entries[index], buffer, name);
        if (problem != SOUND) report(work, index, problem, name);
    }
    free(buffer);
    return 0;
}

/* FALSE when not every thread did its part: a check that did not happen is no check. At the limit the threads still run and use
 * the memory of the work, so the caller ends the process without freeing it. */
static BOOL run_threads(Work *work) {
    HANDLE threads[MAX_THREADS];
    SYSTEM_INFO system;
    GetSystemInfo(&system);
    DWORD wanted = min(max(system.dwNumberOfProcessors, 1), MAX_THREADS), made = 0, code;
    BOOL good = TRUE;
    while (made < wanted && (threads[made] = CreateThread(NULL, 0, check_some, work, 0, NULL)) != NULL) made++;
    if (made == 0) return check_some(work) == 0;
    if (WaitForMultipleObjects(made, threads, TRUE, CHECK_SECONDS * 1000) == WAIT_TIMEOUT) {
        StringCchCopyW(work->finding.file, TEXT_MAX, work->root);
        work->abandoned = TRUE;
        return FALSE;
    }
    for (DWORD i = 0; i < made; i++) {
        good = GetExitCodeThread(threads[i], &code) && code == 0 && good;
        CloseHandle(threads[i]);
    }
    return good;
}

char *read_list(const wchar_t *root, DWORD *size) {
    wchar_t path[MAX_PATH];
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\%s", root, LIST_NAME))) return NULL;
    HANDLE file = open_file(path, FALSE);
    LARGE_INTEGER length = {0};
    char *text = NULL;
    if (file == INVALID_HANDLE_VALUE) return NULL;
    if (GetFileSizeEx(file, &length) && length.QuadPart > 0 && length.QuadPart < LIST_LIMIT)
        text = malloc((size_t)length.QuadPart + 1);
    if (text && (!ReadFile(file, text, (DWORD)length.QuadPart, size, NULL) || *size != (DWORD)length.QuadPart)) {
        free(text);
        text = NULL;
    }
    CloseHandle(file);
    if (text) text[*size] = 0;
    return text;
}

/* The list proves itself: its last line is the hash of the others. */
static BOOL list_is_whole(char *text, DWORD size) {
    static const char first[] = "pados-files 1\n";
    char digest[HASH_TEXT];
    const DWORD tail = 4 + HASH_TEXT + 1; /* "end " hash "\n" */
    if (size < sizeof first - 1 + tail || strlen(text) != size || memcmp(text, first, sizeof first - 1) != 0) return FALSE;
    char *last = text + size - tail;
    if (last[-1] != '\n' || memcmp(last, "end ", 4) != 0 || text[size - 1] != '\n') return FALSE;
    if (!hash_bytes(text, size - tail, digest) || memcmp(digest, last + 4, HASH_TEXT) != 0) return FALSE;
    *last = 0;
    return TRUE;
}

static BOOL windows_has(const char *name) {
    wchar_t path[MAX_PATH], folder[MAX_PATH];
    if (_strnicmp(name, "api-ms-win-", 11) == 0) return TRUE; /* not files: Windows maps these names itself */
    if (!GetSystemDirectoryW(folder, MAX_PATH)) return FALSE;
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\%S", folder, name))) return FALSE;
    return GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

static BOOL read_entry(char *line, Entry *entry) {
    char *end;
    if (strlen(line) < HASH_TEXT + 6 || line[HASH_TEXT] != ' ') return FALSE;
    entry->hash = line;
    entry->size = _strtoui64(line + HASH_TEXT + 1, &end, 10);
    if (end[0] != ' ' || (end[1] != 'x' && end[1] != '-') || end[2] != ' ' || !end[3]) return FALSE;
    entry->native = end[1] == 'x';
    entry->path = end + 3;
    return TRUE;
}

static BOOL read_entries(char *text, Work *work) {
    LONG lines = 0;
    char *next = NULL;
    for (const char *at = text; *at; at++) lines += *at == '\n';
    work->entries = calloc((size_t)lines + 1, sizeof(Entry));
    if (!work->entries) return FALSE;
    strtok_s(text, "\n", &next); /* the first line */
    for (char *line; (line = strtok_s(NULL, "\n", &next)) != NULL;) {
        if (strncmp(line, "system ", 7) == 0) {
            if (!windows_has(line + 7)) {
                work->finding.problem = WINDOWS_PART_MISSING;
                StringCchPrintfW(work->finding.file, TEXT_MAX, L"%S", line + 7);
                return TRUE;
            }
        } else if (!read_entry(line, &work->entries[work->count++])) {
            return FALSE;
        }
    }
    return work->count > 0;
}

static void check_strays(Work *work) {
    const char **names = calloc((size_t)work->count, sizeof *names);
    size_t count = 0;
    if (!names) {
        work->finding.problem = FILE_UNREADABLE;
        return;
    }
    for (LONG i = 0; i < work->count; i++)
        names[count++] = work->entries[i].path;
    work->finding = find_stray(work->root, names, count);
    free((void *)names);
}

Finding check_program(const wchar_t *root, BOOL flush) {
    static Work work;
    ZeroMemory(&work, sizeof work);
    DWORD size = 0;
    char *text = read_list(root, &size);
    work.root = root;
    work.flush = flush;
    if (!text || !list_is_whole(text, size) || !read_entries(text, &work)) {
        work.finding.problem = LIST_DAMAGED;
        StringCchCopyW(work.finding.file, TEXT_MAX, LIST_NAME);
    } else if (work.finding.problem == SOUND) {
        work.damaged = LONG_MAX;
        InitializeCriticalSection(&work.lock);
        if (!run_threads(&work) && work.finding.problem == SOUND) work.finding.problem = FILE_UNREADABLE;
        if (work.abandoned) return work.finding;
        DeleteCriticalSection(&work.lock);
        if (work.finding.problem == SOUND) check_strays(&work);
    }
    free(work.entries);
    free(text);
    return work.finding;
}
