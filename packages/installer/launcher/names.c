/* SPDX-License-Identifier: AGPL-3.0-only */
/* The programs of PostgreSQL read their paths in the code page of Windows. A folder whose name has other characters is given to them by
 * its short name (usable_path in src/pados/install/local_postgres.py), and not every disk makes short names. The setup asks this before
 * it writes anything. A folder that is not there yet is tried out: an empty folder with such a name is made and taken away again. */
#include "check.h"

#include <bcrypt.h>
#include <strsafe.h>

#define SAMPLE 100 /* characters of the name that is tried */

static BOOL in_code_page(const wchar_t *text) {
    BOOL replaced = FALSE;
    if (GetACP() == CP_UTF8) return TRUE;
    return WideCharToMultiByte(CP_ACP, WC_NO_BEST_FIT_CHARS, text, -1, NULL, 0, NULL, &replaced) > 0 && !replaced;
}

static BOOL has_short_name(const wchar_t *path) {
    wchar_t name[MAX_PATH];
    DWORD length = GetShortPathNameW(path, name, MAX_PATH);
    return length > 0 && length < MAX_PATH && in_code_page(name);
}

/* Would Windows give a new folder with this name, in this folder, a short name? TRUE also when none can be made: then the setup cannot
 * make its own there either, and says so. */
static BOOL would_have_short_name(const wchar_t *folder, const wchar_t *name) {
    wchar_t sample[MAX_PATH];
    unsigned long number;
    if (BCryptGenRandom(NULL, (PUCHAR)&number, sizeof number, BCRYPT_USE_SYSTEM_PREFERRED_RNG) != 0) return FALSE;
    if (FAILED(StringCchPrintfW(sample, MAX_PATH, L"%s\\%.*s %08lx", folder, SAMPLE, name, number))) return TRUE;
    if (!CreateDirectoryW(sample, NULL)) return TRUE;
    BOOL good = has_short_name(sample);
    RemoveDirectoryW(sample);
    return good;
}

BOOL postgres_can_read(const wchar_t *path) {
    wchar_t full[MAX_PATH], folder[MAX_PATH], *last, *next = NULL;
    DWORD length = GetFullPathNameW(path, MAX_PATH, full, NULL);
    if (length == 0 || length >= MAX_PATH) return FALSE;
    if (in_code_page(full)) return TRUE;
    StringCchCopyW(folder, MAX_PATH, full);
    while (GetFileAttributesW(folder) == INVALID_FILE_ATTRIBUTES) { /* up to the first folder that is there */
        if ((last = wcsrchr(folder, L'\\')) == NULL) return FALSE; /* no such disk */
        *last = 0;
    }
    if (!in_code_page(folder) && !has_short_name(folder)) return FALSE;
    for (wchar_t *name = wcstok_s(full + wcslen(folder), L"\\", &next); name; name = wcstok_s(NULL, L"\\", &next))
        if (!in_code_page(name) && !would_have_short_name(folder, name)) return FALSE;
    return TRUE;
}
