/* SPDX-License-Identifier: AGPL-3.0-only */
/* The only door to the programs in the folder of PADOS. It checks every file (check.c) before Python or Node starts, so that
 * a damaged file leads to a message of PADOS and never to the error window of Windows, which nobody may be there to close.
 *
 *   PADOS.exe      no console; for shortcuts, sign-in and the setup program (pythonw.exe)
 *   pados-run.exe  the same for a console (python.exe)
 *
 *   [--root FOLDER] [--limit SECONDS] [--report FILE] COMMAND ...
 *     check [--flush]                         only the check
 *     switch new-xxxxxxxx | undo | links [new-xxxxxxxx] | unused [new-xxxxxxxx]      for the setup program (switch.c, links.c, free.c), which holds setup.lock
 *     names FOLDER                            for the setup program: can PostgreSQL read the names of the root and of the data folder? (names.c)
 *     open | start | status | stop | delete-data [...]    python -m pados.install.desktop
 *     cli ...                                 the command line (node cli\bin\pados.js); runs as long as it needs
 *   --quiet: no window. --json: the reason as JSON on the standard output.
 *
 * Exit codes: those of the program, or: 40 damaged, 41 could not run or crashed, 42 took too long, 43 a setup is at work or setup.switch is held,
 * 44 path too long, 45 wrong use, 46 not switched (the version before is whole), 47 half switched, 48 could not stop,
 * 49 PostgreSQL cannot read the name of a folder.
 * stop, delete-data and "cli down" stop PADOS also when a file is damaged (halt.c); the exit code still says damaged. While an update, a
 * backup or a restore is at work they do nothing and answer as an undamaged PADOS does: 4, or 1 for "cli down". Children get no window from Windows for a fault: they inherit the error mode, which
 * CREATE_DEFAULT_ERROR_MODE (used by Exec and ExecWait of NSIS) would take away. */
#include "check.h"

#include <bcrypt.h>
#include <shellapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strsafe.h>

#include "texts.h"

#define MOST_MEMBERS 512 /* PADOS with its database has about 25 processes */
#define END_SECONDS 30
#define MOST_ROUNDS 5
enum { DAMAGED = 40, NOT_STARTED = 41, TIMED_OUT = 42, SETUP_RUNS = 43, TOO_LONG = 44, USAGE = 45, KEPT_OLD = 46, HALF_DONE = 47, NOT_STOPPED = 48, NOT_READABLE = 49 };
enum { CLI_FAILED = 1, STEP_FAILED = 4 }; /* what an undamaged PADOS answers when another command is at work */
#define LINE_MAX_CHARS 32768
#define LOG_LIMIT (256 * 1024)
#define HOUR 3600u
#define UP_EVENT L"PADOS_LAUNCHER_EVENT" /* its name, for pados.install.desktop */

typedef enum { CLEAR = 0, SETUP_WORKS, FOLDERS_HELD } Way;

typedef struct {
    const wchar_t *name;
    DWORD seconds; /* the program inside has its own, shorter limits; this one is for a program that hangs */
} Command;

/* open and start can make a backup before an update, which is given five hours (pados.install.desktop). */
static const Command COMMANDS[] = {{L"open", 6 * HOUR}, {L"start", 6 * HOUR}, {L"status", 300}, {L"stop", 900}, {L"delete-data", 1800}};

typedef struct {
    wchar_t root[MAX_PATH];
    const wchar_t *command, *report, *rest; /* rest: the command line behind the command, untouched */
    DWORD limit;
    BOOL quiet, json, flush, named_root, cli, down, folders;
    const wchar_t *folder; /* of switch */
} Options;

static wchar_t child_line[LINE_MAX_CHARS];

static BOOL chinese(void) {
    return PRIMARYLANGID(GetUserDefaultUILanguage()) == LANG_CHINESE;
}

static void write_utf8(HANDLE file, const wchar_t *text) {
    char bytes[4 * TEXT_MAX];
    DWORD done;
    int size = WideCharToMultiByte(CP_UTF8, 0, text, -1, bytes, sizeof bytes, NULL, NULL);
    if (size > 1) WriteFile(file, bytes, (DWORD)size - 1, &done, NULL);
}

/* One line for each failure, in the program folder: it is there also when nobody saw the window. */
static void write_log(const Options *options, const char *code, const wchar_t *detail) {
    wchar_t path[MAX_PATH], line[2 * TEXT_MAX];
    SYSTEMTIME now;
    LARGE_INTEGER size;
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\pados-start.log", options->root))) return;
    HANDLE file = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return;
    if (GetFileSizeEx(file, &size) && size.QuadPart > LOG_LIMIT) SetEndOfFile(file);
    SetFilePointer(file, 0, NULL, FILE_END);
    GetSystemTime(&now);
    StringCchPrintfW(line, 2 * TEXT_MAX, L"%04u-%02u-%02uT%02u:%02u:%02uZ %s %S %s\r\n", now.wYear, now.wMonth, now.wDay, now.wHour,
                     now.wMinute, now.wSecond, options->command ? options->command : L"-", code, detail);
    write_utf8(file, line);
    CloseHandle(file);
}

/* For the setup program, which reads UTF-16: the code, then the file. */
static void write_report(const Options *options, const char *code, const wchar_t *detail) {
    wchar_t text[2 * TEXT_MAX];
    DWORD done;
    size_t length;
    if (!options->report) return;
    HANDLE file = CreateFileW(options->report, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return;
    StringCchPrintfW(text, 2 * TEXT_MAX, L"\xFEFF%S\r\n%s\r\n", code, detail);
    if (SUCCEEDED(StringCchLengthW(text, 2 * TEXT_MAX, &length))) WriteFile(file, text, (DWORD)(length * sizeof *text), &done, NULL);
    CloseHandle(file);
}

static void json_text(wchar_t *out, size_t size, const wchar_t *text) {
    size_t at = 0;
    for (; *text && at + 7 < size; text++) {
        if (*text == L'"' || *text == L'\\') {
            out[at++] = L'\\';
            out[at++] = *text;
        } else if (*text < 32) {
            StringCchPrintfW(out + at, size - at, L"\\u%04x", *text);
            at += 6;
        } else {
            out[at++] = *text;
        }
    }
    out[at] = 0;
}

static void say(const Options *options, const char *code, const wchar_t *message, const wchar_t *detail) {
    HANDLE out = GetStdHandle(options->json ? STD_OUTPUT_HANDLE : STD_ERROR_HANDLE);
    if (options->json) {
        static wchar_t cause[2 * TEXT_MAX], file[2 * TEXT_MAX], line[4 * TEXT_MAX];
        json_text(cause, 2 * TEXT_MAX, message);
        json_text(file, 2 * TEXT_MAX, detail);
        StringCchPrintfW(line, 4 * TEXT_MAX, L"{\"ok\": false, \"status\": \"FAILED\", \"code\": \"%S\", \"cause\": \"%s\", \"file\": \"%s\"}\n",
                         code, cause, file);
        write_utf8(out, line);
        return;
    }
#ifdef CONSOLE_DOOR
    DWORD mode, done;
    if (GetConsoleMode(out, &mode)) {
        WriteConsoleW(out, message, (DWORD)wcslen(message), &done, NULL);
        WriteConsoleW(out, L"\n", 1, &done, NULL);
    } else {
        write_utf8(out, message);
        write_utf8(out, L"\n");
    }
#else
    if (!options->quiet) MessageBoxW(NULL, message, L"PADOS", MB_OK | MB_ICONERROR | MB_SETFOREGROUND);
#endif
}

static int fail(const Options *options, int exit_code, const char *code, Said text, const wchar_t *first, const wchar_t *second) {
    static wchar_t message[2 * TEXT_MAX];
    DWORD_PTR values[2] = {(DWORD_PTR)first, (DWORD_PTR)second};
    write_log(options, code, first);
    write_report(options, code, first);
    if (!FormatMessageW(FORMAT_MESSAGE_FROM_STRING | FORMAT_MESSAGE_ARGUMENT_ARRAY, chinese() ? text.chinese : text.english, 0, 0, message,
                        2 * TEXT_MAX, (va_list *)values))
        StringCchPrintfW(message, 2 * TEXT_MAX, L"PADOS: %S %s", code, first);
    say(options, code, message, first);
    return exit_code;
}

/* Stopping must be possible also when the program cannot do it: else it could be neither repaired nor removed. 0: nothing runs now. */
static int stop_without_it(const Options *options, const wchar_t *file) {
    static wchar_t left[TEXT_MAX];
    Halt result = halt_program(options->root, left);
    if (result == HALTED) return 0;
    if (result == HALT_BUSY) return fail(options, options->cli ? CLI_FAILED : STEP_FAILED, "PADOS_BUSY", SAY_AT_WORK, file, L"");
    write_log(options, "STILL_RUNNING", left);
    return fail(options, NOT_STOPPED, "NOT_STOPPED", SAY_NOT_STOPPED, file, *left ? left : L"-");
}

static Said in_use_for(const Options *options) {
    if (options->down) return SAY_IN_USE_STOPPED;
    return wcscmp(options->command, L"status") == 0 ? SAY_IN_USE_STATUS : SAY_IN_USE;
}

static int refuse(const Options *options, const Finding *found) {
    Said problem = SAY_PROBLEM[found->problem], text = options->down ? SAY_DAMAGED_STOPPED : SAY_DAMAGED;
    int code = options->down ? stop_without_it(options, found->file) : 0;
    if (code) return code;
    if (found->problem == PATH_TOO_LONG) return fail(options, TOO_LONG, "PATH_TOO_LONG", SAY_LONG, found->file, L"");
    if (found->problem == WINDOWS_PART_MISSING)
        return fail(options, DAMAGED, problem_name(found->problem), SAY_WINDOWS, found->file, L"");
    if (found->problem == FILE_BUSY)
        return fail(options, DAMAGED, problem_name(found->problem), in_use_for(options), found->file, L"");
    return fail(options, DAMAGED, problem_name(found->problem), text, found->file, chinese() ? problem.chinese : problem.english);
}

/* ---- the command line ---------------------------------------------------------------------------------------------- */

/* Skips one argument that has no escaped quotation mark in it (the program itself, our options and our commands). */
static const wchar_t *skip(const wchar_t *at) {
    BOOL quoted = FALSE;
    for (; *at && (quoted || (*at != L' ' && *at != L'\t')); at++)
        if (*at == L'"') quoted = !quoted;
    while (*at == L' ' || *at == L'\t') at++;
    return at;
}

static BOOL own_folder(wchar_t *root) {
    DWORD length = GetModuleFileNameW(NULL, root, MAX_PATH);
    wchar_t *last = wcsrchr(root, L'\\');
    if (length == 0 || length >= MAX_PATH || !last) return FALSE;
    *last = 0;
    return TRUE;
}

static BOOL take_option(Options *options, const wchar_t *name, wchar_t *value) {
    if (wcscmp(name, L"--root") == 0) {
        options->named_root = TRUE;
        DWORD length = GetFullPathNameW(value, MAX_PATH, options->root, NULL);
        return length > 0 && length < MAX_PATH;
    }
    if (wcscmp(name, L"--limit") == 0) return (options->limit = wcstoul(value, NULL, 10)) > 0;
    options->report = value;
    return TRUE;
}

static BOOL is_option(const wchar_t *text) {
    return wcscmp(text, L"--root") == 0 || wcscmp(text, L"--limit") == 0 || wcscmp(text, L"--report") == 0;
}

static BOOL read_command(Options *options) {
    options->cli = wcscmp(options->command, L"cli") == 0;
    static const wchar_t *const of_setup[] = {L"switch", L"undo", L"links", L"unused"};
    for (size_t i = 0; i < ARRAYSIZE(of_setup); i++) options->folders |= wcscmp(options->command, of_setup[i]) == 0;
    options->down |= wcscmp(options->command, L"stop") == 0 || wcscmp(options->command, L"delete-data") == 0;
    if (wcscmp(options->command, L"links") == 0 || wcscmp(options->command, L"unused") == 0) return options->named_root;
    if (wcscmp(options->command, L"names") == 0) return options->named_root && options->folder != NULL;
    if (options->folders) return options->named_root && (options->folder != NULL) == (wcscmp(options->command, L"switch") == 0);
    if (options->cli || wcscmp(options->command, L"check") == 0) return TRUE;
    for (size_t i = 0; i < ARRAYSIZE(COMMANDS); i++)
        if (wcscmp(options->command, COMMANDS[i].name) == 0) {
            if (!options->limit) options->limit = COMMANDS[i].seconds;
            return TRUE;
        }
    return FALSE;
}

static BOOL read_options(Options *options) {
    int count = 0, at = 1;
    wchar_t **words = CommandLineToArgvW(GetCommandLineW(), &count); /* lives as long as the process */
    options->rest = skip(GetCommandLineW());
    options->command = L"open";
    if (!words || !own_folder(options->root)) return FALSE;
    for (; at + 1 < count && is_option(words[at]); at += 2) {
        if (!take_option(options, words[at], words[at + 1])) return FALSE;
        options->rest = skip(skip(options->rest));
    }
    if (at < count) {
        options->command = words[at];
        options->rest = skip(options->rest);
    }
    for (int i = at + 1; i < count; i++) {
        options->quiet |= wcscmp(words[i], L"--quiet") == 0;
        options->json |= wcscmp(words[i], L"--json") == 0;
        options->flush |= wcscmp(words[i], L"--flush") == 0;
    }
    if (at + 1 < count && wcsncmp(words[at + 1], L"--", 2) != 0) options->folder = words[at + 1];
    for (at++; at < count && wcsncmp(words[at], L"--", 2) == 0;) at++; /* "pados --json down" */
    options->down = at < count && wcscmp(options->command, L"cli") == 0 && wcscmp(words[at], L"down") == 0;
    return read_command(options);
}

/* ---- the program ----------------------------------------------------------------------------------------------------- */

#ifdef CONSOLE_DOOR
#define PYTHON L"python.exe"
#else
#define PYTHON L"pythonw.exe"
#endif

static BOOL write_line(const Options *options, wchar_t *program) {
    if (options->cli)
        return SUCCEEDED(StringCchPrintfW(program, MAX_PATH, L"%s\\node\\node.exe", options->root))
               && SUCCEEDED(StringCchPrintfW(child_line, LINE_MAX_CHARS, L"\"%s\" \"%s\\cli\\bin\\pados.js\" %s", program, options->root,
                                             options->rest));
    return SUCCEEDED(StringCchPrintfW(program, MAX_PATH, L"%s\\package\\runtime\\python\\" PYTHON, options->root))
           && SUCCEEDED(StringCchPrintfW(child_line, LINE_MAX_CHARS, L"\"%s\" -I -B -m pados.install.desktop %s %s", program,
                                         options->command, options->rest));
}

static BOOL WINAPI leave_it_to_the_child(DWORD event) {
    return event == CTRL_C_EVENT || event == CTRL_BREAK_EVENT; /* the child gets the same event and decides */
}

static BOOL create(const Options *options, const wchar_t *program, PROCESS_INFORMATION *made) {
    STARTUPINFOW start = {sizeof start};
    start.dwFlags = STARTF_USESTDHANDLES;
    start.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    start.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    start.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    /* Never CREATE_DEFAULT_ERROR_MODE here. */
    return CreateProcessW(program, child_line, NULL, NULL, TRUE, CREATE_SUSPENDED, NULL, options->cli ? NULL : options->root, &start, made);
}

static int not_started(const Options *options, DWORD error) {
    wchar_t number[32];
    StringCchPrintfW(number, 32, L"0x%08lX", error);
    return fail(options, NOT_STARTED, "PROGRAM_NOT_STARTED", SAY_NOT_STARTED, number, L"");
}

/* The members of the job, each held by a handle. From here on the job takes no new one. */
static int hold_members(HANDLE job, HANDLE *members) {
    static BYTE room[sizeof(JOBOBJECT_BASIC_PROCESS_ID_LIST) + MOST_MEMBERS * sizeof(ULONG_PTR)];
    JOBOBJECT_BASIC_PROCESS_ID_LIST *list = (JOBOBJECT_BASIC_PROCESS_ID_LIST *)room;
    JOBOBJECT_BASIC_LIMIT_INFORMATION closed = {0};
    int count = 0;
    closed.LimitFlags = JOB_OBJECT_LIMIT_ACTIVE_PROCESS;
    closed.ActiveProcessLimit = 1;
    SetInformationJobObject(job, JobObjectBasicLimitInformation, &closed, sizeof closed);
    if (!QueryInformationJobObject(job, JobObjectBasicProcessIdList, list, sizeof room, NULL) && GetLastError() != ERROR_MORE_DATA) return 0;
    for (DWORD i = 0; i < list->NumberOfProcessIdsInList && count < MOST_MEMBERS; i++) {
        BOOL inside = FALSE;
        HANDLE one = OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, FALSE, (DWORD)list->ProcessIdList[i]);
        if (one && IsProcessInJob(one, job, &inside) && inside) members[count++] = one; /* not another one that got the number meanwhile */
        else if (one) CloseHandle(one);
    }
    return count;
}

/* TerminateJobObject only asks for the end, and the job counts a process as gone before Windows has taken it away. So the end is
 * awaited on the processes themselves: whoever reads "timed out" may rely on it that nothing of this start runs any more. */
static void end_job(HANDLE job) {
    static HANDLE members[MOST_MEMBERS];
    int count = hold_members(job, members);
    ULONGLONG until = GetTickCount64() + END_SECONDS * 1000;
    TerminateJobObject(job, TIMED_OUT);
    for (int i = 0; i < count; i++) {
        ULONGLONG now = GetTickCount64();
        WaitForSingleObject(members[i], now < until ? (DWORD)(until - now) : 0);
        CloseHandle(members[i]);
    }
}

/* One command gives one answer. The child takes the turn before it answers with --json, and at the end of "start"; this program takes it at
 * the limit. When the child was first, its work is done and it only has to end. */
static BOOL child_was_first(HANDLE turn) {
    return turn && WaitForSingleObject(turn, 0) == WAIT_TIMEOUT;
}

/* The job holds exactly what the child starts. It ends nothing by itself: the server outlives this program on purpose. */
static int wait_for(const Options *options, const PROCESS_INFORMATION *child, HANDLE job, HANDLE up, HANDLE turn) {
    DWORD code = 0, limit = options->cli ? INFINITE : min(options->limit, 24 * HOUR) * 1000;
    BOOL answered = FALSE;
    if (WaitForSingleObject(child->hProcess, limit) == WAIT_TIMEOUT
        && (!(answered = child_was_first(turn)) || WaitForSingleObject(child->hProcess, END_SECONDS * 1000) == WAIT_TIMEOUT)) {
        wchar_t number[32];
        /* The server runs and is healthy: then only the program that hangs (a page, a question) is ended, not the server. */
        if (up && WaitForSingleObject(up, 0) == WAIT_OBJECT_0) TerminateProcess(child->hProcess, TIMED_OUT);
        else end_job(job);
        WaitForSingleObject(child->hProcess, 10000);
        StringCchPrintfW(number, 32, L"%lu", limit / 1000);
        if (answered) {
            write_log(options, "PROGRAM_TIMED_OUT", number);
            return TIMED_OUT;
        }
        return fail(options, TIMED_OUT, "PROGRAM_TIMED_OUT", SAY_TIMED_OUT, number, L"");
    }
    if (!GetExitCodeProcess(child->hProcess, &code)) return not_started(options, GetLastError());
    return code >= 0xC0000000 && code != STATUS_CONTROL_C_EXIT ? not_started(options, code) : (int)code;
}

/* pados.install.desktop sets "up" when the server is healthy, and waits for "turn", which only one can get. The names are only known to
 * what this program starts. */
static HANDLE make_events(HANDLE *turn) {
    wchar_t name[64], second[64];
    GUID id;
    if (BCryptGenRandom(NULL, (PUCHAR)&id, sizeof id, BCRYPT_USE_SYSTEM_PREFERRED_RNG) != 0) return NULL;
    StringCchPrintfW(name, ARRAYSIZE(name), L"Local\\PADOS-up-%08lx%08lx", id.Data1, *(unsigned long *)id.Data4);
    StringCchPrintfW(second, ARRAYSIZE(second), L"%s-answer", name);
    *turn = CreateEventW(NULL, FALSE, TRUE, second);
    return SetEnvironmentVariableW(UP_EVENT, name) ? CreateEventW(NULL, TRUE, FALSE, name) : NULL;
}

static void halt_unstarted(const Options *options) {
    static wchar_t left[TEXT_MAX];
    Halt result = halt_program(options->root, left);
    if (result != HALTED) write_log(options, result == HALT_BUSY ? "PADOS_BUSY" : "STILL_RUNNING", left);
}

static int run(const Options *options) {
    wchar_t program[MAX_PATH];
    PROCESS_INFORMATION child = {0};
    HANDLE turn = NULL, job = options->cli ? NULL : CreateJobObjectW(NULL, NULL), up = options->cli ? NULL : make_events(&turn);
    if (!write_line(options, program)) return not_started(options, ERROR_FILENAME_EXCED_RANGE);
    SetConsoleCtrlHandler(leave_it_to_the_child, TRUE);
    if (!create(options, program, &child)) return not_started(options, GetLastError());
    if (!options->cli && (!job || !AssignProcessToJobObject(job, child.hProcess))) { /* without a job nothing could end all of it */
        DWORD error = GetLastError();
        TerminateProcess(child.hProcess, NOT_STARTED); /* it has not run yet */
        return not_started(options, error);
    }
    ResumeThread(child.hThread);
    CloseHandle(child.hThread);
    int code = wait_for(options, &child, job, up, turn);
    CloseHandle(child.hProcess);
    if (job) CloseHandle(job);
    if (up) CloseHandle(up);
    if (turn) CloseHandle(turn);
    if (code == NOT_STARTED && options->down) halt_unstarted(options); /* nothing else could stop it */
    return code;
}

/* The setup program holds setup.lock open as long as it works. Its own copy of this program names the root. */
static BOOL setup_works(const Options *options) {
    wchar_t path[MAX_PATH];
    if (options->named_root || FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\setup.lock", options->root))) return FALSE;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return GetLastError() == ERROR_SHARING_VIOLATION;
    CloseHandle(file);
    return FALSE;
}

/* What a killed setup left. The setup does this itself; a person who starts PADOS first gets the version before. The child of the killed
 * setup may still move folders: then this waits for it, and refuses when it takes too long. */
static Way finish_interrupted(const Options *options) {
    wchar_t path[MAX_PATH], name[TEXT_MAX];
    if (options->named_root || (!switch_waits(options->root) && !folders_locked(options->root))) return CLEAR;
    if (FAILED(StringCchPrintfW(path, MAX_PATH, L"%s\\setup.lock", options->root))) return SETUP_WORKS;
    HANDLE folders = lock_folders(options->root);
    if (folders == INVALID_HANDLE_VALUE) return setup_works(options) ? SETUP_WORKS : FOLDERS_HELD;
    HANDLE lock = take_file(path);
    if (lock != INVALID_HANDLE_VALUE) {
        undo_switch(options->root, name); /* the check says whether it is whole */
        CloseHandle(lock);
    }
    CloseHandle(folders);
    return lock != INVALID_HANDLE_VALUE ? CLEAR : SETUP_WORKS;
}

/* setup.switch is a folder, or somebody else has it open: no start, for the folders may be in motion. Stopping needs no file of them. */
static int say_held(const Options *options) {
    int code = options->down ? stop_without_it(options, L"setup.switch") : 0;
    return code ? code : fail(options, SETUP_RUNS, "SETUP_SWITCH_HELD", options->down ? SAY_HELD_STOPPED : SAY_HELD, L"setup.switch", L"");
}

static Finding examine(const Options *options) {
    Finding found = check_program(options->root, options->flush);
    if (found.problem == SOUND && (found.problem = check_record(options->root)) != SOUND) StringCchCopyW(found.file, TEXT_MAX, L"install.txt");
    return found;
}

/* Damage counts only when it is found twice: a setup can have begun during the first look, and can have been ended or undone since.
 * FALSE: *code is the answer. */
static BOOL look(const Options *options, Finding *found, int *code) {
    for (int round = 1;; round++) {
        Way way = setup_works(options) ? SETUP_WORKS : finish_interrupted(options);
        if (way == CLEAR) {
            *found = examine(options);
            /* An exchange that nobody can take back (a file of it is held) is damage as well, when no setup is at work after all rounds. */
            BOOL settled = round == MOST_ROUNDS || !switch_waits(options->root);
            if (found->problem == SOUND || (round > 1 && !setup_works(options) && settled) || options->named_root) return TRUE;
            if (round < MOST_ROUNDS) continue;
            way = SETUP_WORKS;
        }
        *code = way == FOLDERS_HELD ? say_held(options) : fail(options, SETUP_RUNS, "SETUP_IS_AT_WORK", SAY_BUSY, L"", L"");
        return FALSE;
    }
}

static Switched change(const Options *options, wchar_t *name) {
    if (wcscmp(options->command, L"switch") == 0) return make_switch(options->root, options->folder, name);
    BOOL good = wcscmp(options->command, L"undo") == 0     ? undo_switch(options->root, name)
                : wcscmp(options->command, L"unused") == 0 ? nothing_used(options->root, options->folder, name)
                                                           : remove_links(options->root, options->folder, name);
    return good ? SWITCHED : HALF_SWITCHED;
}

static int change_folders(const Options *options) {
    static wchar_t name[TEXT_MAX];
    HANDLE lock = lock_folders(options->root);
    BOOL allowed = lock != INVALID_HANDLE_VALUE && caller_lives();
    Switched result = allowed ? change(options, name) : NOT_SWITCHED;
    if (lock != INVALID_HANDLE_VALUE) CloseHandle(lock);
    if (!allowed) {
        write_report(options, "SETUP_IS_AT_WORK", L"setup.switch");
        return SETUP_RUNS;
    }
    if (result == SWITCHED) return 0;
    const char *code = result == NOT_SWITCHED ? "NOT_SWITCHED" : "NOT_FINISHED";
    write_log(options, in_use && wcscmp(options->command, L"unused") == 0 ? "FILE_IN_USE" : code, name); /* it only looked: nothing is unfinished */
    write_report(options, in_use ? "FILE_IN_USE" : code, name);
    return result == NOT_SWITCHED ? KEPT_OLD : HALF_DONE;
}

static int check_names(const Options *options) {
    const wchar_t *const folders[] = {options->root, options->folder};
    for (size_t i = 0; i < ARRAYSIZE(folders); i++)
        if (!postgres_can_read(folders[i])) {
            write_report(options, "FOLDER_NAME_NOT_READABLE", folders[i]);
            return NOT_READABLE;
        }
    return 0;
}

static int launch(void) {
    static Options options;
    static Finding found;
    int code = 0;
    SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32); /* before anything loads another DLL */
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    if (!read_options(&options)) return USAGE;
    if (options.folders || options.flush) tries *= 3; /* the setup asks */
    if (options.folders) return change_folders(&options);
    if (wcscmp(options.command, L"names") == 0) return check_names(&options);
    if (!look(&options, &found, &code)) return code;
    if (found.problem != SOUND) return refuse(&options, &found);
    return wcscmp(options.command, L"check") == 0 ? 0 : run(&options);
}

#ifdef CONSOLE_DOOR
int wmain(void) {
    return launch();
}
#else
int WINAPI wWinMain(HINSTANCE instance, HINSTANCE before, PWSTR line, int show) {
    (void)instance, (void)before, (void)line, (void)show;
    return launch();
}
#endif
