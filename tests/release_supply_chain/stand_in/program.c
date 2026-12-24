/* SPDX-License-Identifier: AGPL-3.0-only */
/* Stand-in for python.exe, pythonw.exe and node.exe in tests of the start program. STAND_IN says what it does. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

__declspec(dllimport) int part(void);

static void start_grandchild(const char *program) {
    STARTUPINFOA start = {sizeof start};
    PROCESS_INFORMATION made;
    SetEnvironmentVariableA("STAND_IN", "hang");
    if (CreateProcessA(program, NULL, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &start, &made)) printf("%lu\n", made.dwProcessId);
}

int main(int count, char **words) {
    char does[64] = "";
    GetEnvironmentVariableA("STAND_IN", does, sizeof does);
    if (strcmp(does, "crash") == 0) RaiseException(0xC0000005, EXCEPTION_NONCONTINUABLE, 0, NULL);
    if (strcmp(does, "family") == 0) {
        char program[MAX_PATH];
        GetModuleFileNameA(NULL, program, MAX_PATH);
        start_grandchild(program);
        fflush(stdout);
        strcpy_s(does, sizeof does, "hang");
    }
    if (strcmp(does, "hang") == 0) Sleep(INFINITE);
    printf("mode=%u\n", GetErrorMode());
    for (int i = 1; i < count; i++) printf("%s\n", words[i]);
    return does[0] ? atoi(does) : part();
}
