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

int main(int count, char **words) {
    char does[64] = "";
    GetEnvironmentVariableA("STAND_IN", does, sizeof does);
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
