/* SPDX-License-Identifier: AGPL-3.0-only */
/* Stops a PADOS whose own programs may be damaged, so without Python, Node or pg_ctl. Only programs of this installation: those with a
 * name of ours that run from the program folder or from the runtime in the data folder. The server is asked first and the database gets
 * the same message that `pg_ctl stop -m fast` sends (a byte in its own named pipe); nothing ends PostgreSQL by force. */
#include "check.h"

#include <stdlib.h>
#include <string.h>
#include <strsafe.h>
#include <tlhelp32.h>
#include <winternl.h>

#define MOST 256
#define FAST 2      /* SIGINT: ends the connections, writes everything, stops */
#define BUSY_SECONDS 30
#define PROCESS_NAME_OF_ID 88 /* SystemProcessIdInformation */
#define IMMEDIATE 3 /* SIGQUIT: stops at once; the next start replays the journal */

typedef struct {
    DWORD id, parent;
    HANDLE process;
    BOOL database;
} Member;

typedef struct {
    HANDLE id; /* in */
    UNICODE_STRING name;
} ProcessName; /* SystemProcessIdInformation */

typedef struct {
    wchar_t root[MAX_PATH], home[MAX_PATH];               /* both with '\' at the end */
    wchar_t root_device[MAX_PATH], home_device[MAX_PATH]; /* the same as \Device\HarddiskVolume... */
    wchar_t root_short[MAX_PATH], home_short[MAX_PATH];   /* and by their short names, as PostgreSQL can have been started (names.c) */
    wchar_t *left;                                        /* TEXT_MAX: programs of ours that this account may not end */
    Member members[MOST];
    int count;
} Family;

/* ---- the programs ----------------------------------------------------------------------------------------------------- */

static BOOL has_our_name(const wchar_t *name) {
    static const wchar_t *const names[] = {L"node.exe", L"python.exe", L"pythonw.exe", L"postgres.exe", L"pg_ctl.exe", L"pg_dump.exe",
                                           L"pg_restore.exe", L"initdb.exe", L"PADOS.exe", L"pados-run.exe"};
    for (size_t i = 0; i < ARRAYSIZE(names); i++)
        if (_wcsicmp(name, names[i]) == 0) return TRUE;
    return FALSE;
}

static BOOL is_below(const wchar_t *path, const wchar_t *folder, const wchar_t *inner) {
    size_t length = wcslen(folder);
    return length > 0 && _wcsnicmp(path, folder, length) == 0 && _wcsnicmp(path + length, inner, wcslen(inner)) == 0;
}

/* Of the program folder itself. PADOS-Data in it is a data folder (record.c): what runs there counts only when it is the one in use. */
static BOOL is_of_program(const wchar_t *path, const wchar_t *root) {
    return is_below(path, root, L"") && !is_below(path, root, L"PADOS-Data\\");
}

static void let_go(Family *family) {
    for (int i = 0; i < family->count; i++) CloseHandle(family->members[i].process);
    family->count = 0;
}

static void name_left(Family *family, const wchar_t *name, DWORD id) {
    wchar_t one[MAX_PATH + 16];
    StringCchPrintfW(one, ARRAYSIZE(one), L"%s%s (%lu)", *family->left ? L", " : L"", name, id);
    StringCchCatW(family->left, TEXT_MAX, one);
}

static void device_folder(const wchar_t *folder, DWORD kind, wchar_t *device) {
    *device = 0;
    HANDLE file = CreateFileW(folder, 0, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (file == INVALID_HANDLE_VALUE) return;
    DWORD length = GetFinalPathNameByHandleW(file, device, MAX_PATH, VOLUME_NAME_NT | kind);
    CloseHandle(file);
    if (length == 0 || length >= MAX_PATH || FAILED(StringCchCatW(device, MAX_PATH, L"\\"))) *device = 0;
}

static void device_folders(const wchar_t *folder, wchar_t *device, wchar_t *by_short_name) {
    wchar_t name[MAX_PATH];
    DWORD length = GetShortPathNameW(folder, name, MAX_PATH);
    device_folder(folder, FILE_NAME_NORMALIZED, device);
    *by_short_name = 0;
    if (length > 0 && length < MAX_PATH) device_folder(name, FILE_NAME_OPENED, by_short_name);
}

/* A program with other rights (started as administrator, or by another account) cannot be opened, but Windows tells its path. */
static BOOL is_ours_by_name(const Family *family, DWORD id) {
    static wchar_t path[2 * MAX_PATH];
    ProcessName ask = {ULongToHandle(id), {0, sizeof path - sizeof *path, path}};
    if (NtQuerySystemInformation((SYSTEM_INFORMATION_CLASS)PROCESS_NAME_OF_ID, &ask, sizeof ask, NULL) < 0) return FALSE;
    path[ask.name.Length / sizeof *path] = 0;
    return is_of_program(path, family->root_device) || is_below(path, family->home_device, L"runtime\\")
           || is_of_program(path, family->root_short) || is_below(path, family->home_short, L"runtime\\");
}

static BOOL look(Family *family) {
    PROCESSENTRY32W entry = {sizeof entry};
    let_go(family);
    *family->left = 0;
    HANDLE all = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (all == INVALID_HANDLE_VALUE) return FALSE;
    for (BOOL more = Process32FirstW(all, &entry); more && family->count < MOST; more = Process32NextW(all, &entry)) {
        wchar_t path[MAX_PATH], full[MAX_PATH];
        DWORD length = MAX_PATH;
        if (entry.th32ProcessID == GetCurrentProcessId() || !has_our_name(entry.szExeFile)) continue;
        HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE, FALSE, entry.th32ProcessID);
        if (!process) {
            if (is_ours_by_name(family, entry.th32ProcessID)) name_left(family, entry.szExeFile, entry.th32ProcessID);
            continue;
        }
        if (QueryFullProcessImageNameW(process, 0, path, &length)) {
            if (!GetLongPathNameW(path, full, MAX_PATH)) StringCchCopyW(full, MAX_PATH, path);
            if (is_of_program(full, family->root) || is_below(full, family->home, L"runtime\\")) {
                Member one = {entry.th32ProcessID, entry.th32ParentProcessID, process, _wcsicmp(entry.szExeFile, L"postgres.exe") == 0};
                if (WaitForSingleObject(process, 0) == WAIT_TIMEOUT) {
                    family->members[family->count++] = one;
                    continue;
                }
            }
        }
        CloseHandle(process);
    }
    CloseHandle(all);
    return TRUE;
}

static int count_of(const Family *family, BOOL database) {
    int count = 0;
    for (int i = 0; i < family->count; i++) count += family->members[i].database == database;
    return count;
}

/* ---- the server -------------------------------------------------------------------------------------------------------- */

/* The value of "name": in services.json, which our command line wrote with JSON.stringify. */
static BOOL value_of(const char *text, const char *name, char *value, size_t size) {
    const char *at = strstr(text, name);
    size_t length = 0;
    if (!at || !(at = strchr(at + strlen(name), ':'))) return FALSE;
    for (at++; *at == ' ' || *at == '"'; at++) continue;
    while (at[length] && !strchr("\",}\r\n ", at[length])) length++;
    return length > 0 && SUCCEEDED(StringCchCopyNA(value, size, at, length));
}

static HANDLE member(const Family *family, DWORD id) {
    for (int i = 0; i < family->count; i++)
        if (family->members[i].id == id) return family->members[i].process;
    return NULL;
}

/* state\api.stop with the id of the instance: the server finishes its requests and ends (packages/cli/lib/services.js). */
static void ask_server(const Family *family) {
    static char text[8192];
    wchar_t path[MAX_PATH];
    char id[128], number[32];
    DWORD size = 0, done;
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%sstate\\services.json", family->home))) return;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return;
    if (!ReadFile(file, text, sizeof text - 1, &size, NULL)) size = 0;
    CloseHandle(file);
    text[size] = 0;
    if (!value_of(text, "\"instance_id\"", id, sizeof id) || !value_of(text, "\"pid\"", number, sizeof number)) return;
    /* PADOS-Data beside the program can be the folder of somebody else, who chose these numbers. Nothing here can ask Windows whether a
     * person confirmed it (src/pados/install/data_place.py), so nothing is written into it; the server is ended without this message. */
    if (is_below(family->home, family->root, L"PADOS-Data\\")) return;
    HANDLE server = member(family, strtoul(number, NULL, 10));
    if (!server || FAILED(StringCchPrintfW(path, MAX_PATH, L"%sstate\\api.stop", family->home))) return;
    file = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return;
    WriteFile(file, id, (DWORD)strlen(id), &done, NULL);
    CloseHandle(file);
    WaitForSingleObject(server, 10000);
    DeleteFileW(path);
}

static void end_programs(Family *family) {
    for (int round = 0; round < 20 && look(family) && count_of(family, FALSE) > 0; round++) {
        for (int i = 0; i < family->count; i++)
            if (!family->members[i].database) TerminateProcess(family->members[i].process, 1);
        Sleep(100);
    }
}

/* ---- the database ------------------------------------------------------------------------------------------------------- */

static void signal_databases(const Family *family, BYTE signal) {
    for (int i = 0; i < family->count; i++) {
        const Member *one = &family->members[i];
        BOOL child = FALSE;
        wchar_t pipe[64];
        BYTE answer;
        DWORD got;
        for (int j = 0; j < family->count; j++) child |= family->members[j].database && family->members[j].id == one->parent;
        if (!one->database || child) continue; /* the first process of a server stops its others */
        StringCchPrintfW(pipe, ARRAYSIZE(pipe), L"\\\\.\\pipe\\pgsignal_%lu", one->id);
        CallNamedPipeW(pipe, &signal, 1, &answer, 1, &got, 2000);
    }
}

static BOOL stop_databases(Family *family, BYTE signal, DWORD seconds) {
    for (ULONGLONG end = GetTickCount64() + seconds * 1000ull; look(family) && count_of(family, TRUE) > 0; Sleep(500)) {
        if (GetTickCount64() > end) return FALSE;
        signal_databases(family, signal); /* a server that still starts does not hear the first one */
    }
    return count_of(family, TRUE) == 0;
}

/* ---- the lock of an update, a backup or a restore ---------------------------------------------------------------------- */

/* The named pipe of packages/cli/lib/lifecycle-lock.js: whoever has made it is at work, and no command begins while we have it.
 * FALSE: another one still has it. Without a usable id no command can have taken it. */
static BOOL lock_commands(const Family *family, HANDLE *lock) {
    wchar_t path[MAX_PATH], pipe[64];
    char id[33] = "";
    DWORD size = 0;
    *lock = INVALID_HANDLE_VALUE;
    if (!*family->home || FAILED(StringCchPrintfW(path, MAX_PATH, L"%sstate\\lifecycle.id", family->home))) return TRUE;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return TRUE;
    if (!ReadFile(file, id, 32, &size, NULL)) size = 0;
    CloseHandle(file);
    if (size != 32 || strspn(id, "0123456789abcdef") != 32) return TRUE;
    StringCchPrintfW(pipe, ARRAYSIZE(pipe), L"\\\\.\\pipe\\pados-%S", id);
    for (ULONGLONG end = GetTickCount64() + BUSY_SECONDS * 1000;; Sleep(250)) {
        *lock = CreateNamedPipeW(pipe, PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE, PIPE_REJECT_REMOTE_CLIENTS, 1, 0, 0, 0, NULL);
        if (*lock != INVALID_HANDLE_VALUE) return TRUE;
        if (GetTickCount64() > end) return FALSE;
    }
}

/* state\\data-work.lock (src/pados/install/data_work.py): a backup or a migration that the pages or another program started has only this
 * one. The first byte is locked as Python's msvcrt.locking does it. */
static BOOL lock_data(const Family *family, HANDLE *lock) {
    wchar_t path[MAX_PATH];
    *lock = INVALID_HANDLE_VALUE;
    if (!*family->home || FAILED(StringCchPrintfW(path, MAX_PATH, L"%sstate\\data-work.lock", family->home))) return TRUE;
    *lock = CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (*lock == INVALID_HANDLE_VALUE) return TRUE; /* no such work was ever done */
    for (ULONGLONG end = GetTickCount64() + BUSY_SECONDS * 1000; !LockFile(*lock, 0, 0, 1, 0); Sleep(250))
        if (GetTickCount64() > end) return FALSE;
    return TRUE;
}

static void give_back(HANDLE lock) {
    if (lock != INVALID_HANDLE_VALUE) CloseHandle(lock);
}

static Halt halt_family(Family *family) {
    if (!look(family)) return HALT_LEFT;
    ask_server(family);
    end_programs(family);
    BOOL good = stop_databases(family, FAST, 60) || stop_databases(family, IMMEDIATE, 30);
    if (!look(family)) return HALT_LEFT;
    for (int i = 0; i < family->count; i++) name_left(family, family->members[i].database ? L"postgres.exe" : L"PADOS", family->members[i].id);
    return good && !*family->left ? HALTED : HALT_LEFT;
}

Halt halt_program(const wchar_t *root, wchar_t *left) {
    static Family family;
    HANDLE commands, data = INVALID_HANDLE_VALUE;
    *left = 0;
    family.left = left;
    if (!as_folder(root, family.root)) return HALT_LEFT;
    if (!find_home(root, family.home)) family.home[0] = 0;
    device_folders(family.root, family.root_device, family.root_short);
    device_folders(family.home, family.home_device, family.home_short);
    Halt result = lock_commands(&family, &commands) && lock_data(&family, &data) ? halt_family(&family) : HALT_BUSY;
    let_go(&family);
    give_back(data);
    give_back(commands);
    return result;
}
