/* SPDX-License-Identifier: AGPL-3.0-only */
/* Stops a PADOS whose own programs may be damaged, so without Python, Node or pg_ctl. Only programs of this installation: those with a
 * name of ours that run from the program folder or from the runtime in the data folder. The server is asked first and the database gets
 * the same message that `pg_ctl stop -m fast` sends (a byte in its own named pipe); nothing ends PostgreSQL by force. */
#include "check.h"

#include <stdlib.h>
#include <string.h>
#include <strsafe.h>
#include <tlhelp32.h>

#define MOST 256
#define FAST 2      /* SIGINT: ends the connections, writes everything, stops */
#define IMMEDIATE 3 /* SIGQUIT: stops at once; the next start replays the journal */

typedef struct {
    DWORD id, parent;
    HANDLE process;
    BOOL database;
} Member;

typedef struct {
    wchar_t root[MAX_PATH], home[MAX_PATH]; /* both with '\' at the end */
    Member members[MOST];
    int count;
} Family;

/* ---- the data folder ------------------------------------------------------------------------------------------------- */

static BOOL as_folder(const wchar_t *text, wchar_t *folder) {
    wchar_t full[MAX_PATH];
    DWORD length = GetFullPathNameW(text, MAX_PATH, full, NULL);
    if (length == 0 || length >= MAX_PATH) return FALSE;
    length = GetLongPathNameW(full, folder, MAX_PATH);
    if (length == 0 || length >= MAX_PATH - 1) return FALSE;
    return folder[length - 1] == L'\\' || SUCCEEDED(StringCchCatW(folder, MAX_PATH, L"\\"));
}

/* home=... in install.txt (UTF-16), else PADOS_HOME, else %LOCALAPPDATA%\PADOS: as pados.install.desktop does. */
static BOOL recorded_home(const wchar_t *root, wchar_t *home) {
    static wchar_t text[4096];
    wchar_t path[MAX_PATH];
    DWORD size = 0;
    StringCchPrintfW(path, MAX_PATH, L"%sinstall.txt", root);
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (!ReadFile(file, text, sizeof text - sizeof *text, &size, NULL)) size = 0;
    CloseHandle(file);
    text[size / sizeof *text] = 0;
    wchar_t *next = NULL;
    for (wchar_t *line = wcstok_s(text, L"\xFEFF\r\n", &next); line; line = wcstok_s(NULL, L"\xFEFF\r\n", &next))
        if (wcsncmp(line, L"home=", 5) == 0 && line[5]) return as_folder(line + 5, home);
    return FALSE;
}

static BOOL find_home(const wchar_t *root, wchar_t *home) {
    wchar_t value[MAX_PATH], path[MAX_PATH];
    if (recorded_home(root, home)) return TRUE;
    DWORD length = GetEnvironmentVariableW(L"PADOS_HOME", value, MAX_PATH);
    if (length > 0 && length < MAX_PATH) return as_folder(value, home);
    length = GetEnvironmentVariableW(L"LOCALAPPDATA", value, MAX_PATH);
    return length > 0 && length < MAX_PATH && SUCCEEDED(StringCchPrintfW(path, MAX_PATH, L"%s\\PADOS", value)) && as_folder(path, home);
}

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

static void let_go(Family *family) {
    for (int i = 0; i < family->count; i++) CloseHandle(family->members[i].process);
    family->count = 0;
}

static BOOL look(Family *family) {
    PROCESSENTRY32W entry = {sizeof entry};
    let_go(family);
    HANDLE all = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (all == INVALID_HANDLE_VALUE) return FALSE;
    for (BOOL more = Process32FirstW(all, &entry); more && family->count < MOST; more = Process32NextW(all, &entry)) {
        wchar_t path[MAX_PATH], full[MAX_PATH];
        DWORD length = MAX_PATH;
        if (entry.th32ProcessID == GetCurrentProcessId() || !has_our_name(entry.szExeFile)) continue;
        HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE, FALSE, entry.th32ProcessID);
        if (!process) continue; /* of another account */
        if (QueryFullProcessImageNameW(process, 0, path, &length)) {
            if (!GetLongPathNameW(path, full, MAX_PATH)) StringCchCopyW(full, MAX_PATH, path);
            if (is_below(full, family->root, L"") || is_below(full, family->home, L"runtime\\")) {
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

BOOL halt_program(const wchar_t *root) {
    static Family family;
    if (!as_folder(root, family.root)) return FALSE;
    if (!find_home(family.root, family.home)) family.home[0] = 0;
    if (!look(&family)) return FALSE;
    ask_server(&family);
    end_programs(&family);
    BOOL good = stop_databases(&family, FAST, 60) || stop_databases(&family, IMMEDIATE, 30);
    good = look(&family) && family.count == 0 && good;
    let_go(&family);
    return good;
}
