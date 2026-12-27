/* SPDX-License-Identifier: AGPL-3.0-only */
/* Stand-in for python.exe, pythonw.exe and node.exe in tests of the start program. STAND_IN says what it does. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

__declspec(dllimport) int part(void);

/* The path as UTF-16: a folder can have a name that the code page of this Windows does not know. */
static void start_grandchild(const char *does) {
    STARTUPINFOW start = {sizeof start};
    PROCESS_INFORMATION made;
    wchar_t program[MAX_PATH];
    GetModuleFileNameW(NULL, program, MAX_PATH);
    SetEnvironmentVariableA("STAND_IN", does);
    if (CreateProcessW(program, NULL, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &start, &made)) printf("%lu\n", made.dwProcessId);
    else printf("no grandchild: error %lu\n", GetLastError());
}

/* What the uninstaller asks PADOS for: "delete all" deletes TEST_HOME, "delete part" fails after its first file, "delete held" before it,
 * "delete slow" waits after it, "delete kept" and "delete away" answer that the data stays or cannot be reached, "delete nothing"
 * that PADOS never ran, "delete in use" that a file is in use and nothing was deleted. Without the folder the answer is 6;
 * "delete old" says "deleted" all the same, as versions before did, and "delete empty" for a folder that is there and has nothing.
 * "delete rest" deletes the data and answers that something of the owner stays. "delete slowly X" makes the file TEST_HOME.asked, waits
 * five seconds, and does X. */
static int delete_data(const char *how) {
    wchar_t home[MAX_PATH], path[MAX_PATH];
    GetEnvironmentVariableW(L"TEST_HOME", home, MAX_PATH);
    if (strncmp(how, "slowly ", 7) == 0) {
        swprintf_s(path, MAX_PATH, L"%s.asked", home);
        CloseHandle(CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL));
        Sleep(5000);
        how += 7;
    }
    if (strcmp(how, "held") == 0) return 4;
    if (strcmp(how, "kept") == 0) return 3;
    if (strcmp(how, "away") == 0) return 5;
    if (strcmp(how, "nothing") == 0) return 8;
    if (strcmp(how, "in use") == 0) return 9;
    if (strcmp(how, "broken") == 0) return 1;
    if (strcmp(how, "empty") == 0 || strcmp(how, "old") == 0) return 0;
    if (GetFileAttributesW(home) == INVALID_FILE_ATTRIBUTES) return 6;
    swprintf_s(path, MAX_PATH, L"%s\\config\\pados.env", home);
    DeleteFileW(path);
    if (strcmp(how, "part") == 0) return 4;
    if (strcmp(how, "slow") == 0) Sleep(5000);
    swprintf_s(path, MAX_PATH, L"%s\\config", home);
    RemoveDirectoryW(path);
    if (strcmp(how, "rest") == 0) return 7;
    RemoveDirectoryW(home);
    return 0;
}

/* As pados.install.desktop: whoever takes the turn first gives the only answer. TRUE when there is no such turn. */
static BOOL take_turn(void) {
    char name[64] = "";
    HANDLE turn;
    if (!GetEnvironmentVariableA("PADOS_LAUNCHER_EVENT", name, sizeof name)) return TRUE;
    strcat_s(name, sizeof name, "-answer");
    turn = OpenEventA(SYNCHRONIZE, FALSE, name);
    return !turn || WaitForSingleObject(turn, 0) == WAIT_OBJECT_0;
}

int main(int count, char **words) {
    char does[64] = "";
    GetEnvironmentVariableA("STAND_IN", does, sizeof does);
    if (strncmp(does, "delete ", 7) == 0) {
        for (int i = 1; i < count; i++)
            if (strcmp(words[i], "delete-data") == 0) return delete_data(does + 7);
        return 0;
    }
    if (strcmp(does, "crash") == 0) RaiseException(0xC0000005, EXCEPTION_NONCONTINUABLE, 0, NULL);
    if (strcmp(does, "slow end") == 0) { /* Windows needs a moment to take back this much memory when the program is ended */
        const size_t size = (size_t)1 << 30;
        char *memory = VirtualAlloc(NULL, size, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
        if (memory) memset(memory, 1, size);
        strcpy_s(does, sizeof does, "hang");
    }
    if (strcmp(does, "family") == 0 || strcmp(does, "slow family") == 0) {
        const char *grandchild = strcmp(does, "family") == 0 ? "hang" : "slow end";
        start_grandchild(grandchild);
        fflush(stdout);
        strcpy_s(does, sizeof does, "hang");
    }
    if (strncmp(does, "answer ", 7) == 0) { /* gives its answer, and ends only so many seconds later with 7 */
        if (!take_turn()) return 42;
        printf("{\"status\": \"RUNNING\"}\n");
        fflush(stdout);
        Sleep(1000 * atoi(does + 7));
        return 7;
    }
    if (strcmp(does, "server") == 0) { /* the server is up, and then this program waits for a person */
        char name[64] = "";
        HANDLE up;
        start_grandchild("hang");
        fflush(stdout);
        GetEnvironmentVariableA("PADOS_LAUNCHER_EVENT", name, sizeof name);
        if ((up = OpenEventA(EVENT_MODIFY_STATE, FALSE, name)) != NULL) SetEvent(up);
        printf("up\n");
        fflush(stdout);
        strcpy_s(does, sizeof does, "hang");
    }
    if (strcmp(does, "hang") == 0) Sleep(INFINITE);
    printf("mode=%u\n", GetErrorMode());
    for (int i = 1; i < count; i++) printf("%s\n", words[i]);
    return does[0] ? atoi(does) : part();
}
