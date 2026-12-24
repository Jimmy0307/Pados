/* SPDX-License-Identifier: AGPL-3.0-only */
/* The check of the program folder against the list that the build wrote (pados-files.txt). Needs only Windows itself. */
#pragma once
#include <windows.h>

#define TEXT_MAX 1024
#define LIST_NAME L"pados-files.txt"

typedef enum { SOUND = 0, LIST_DAMAGED, FILE_MISSING, FILE_SIZE, FILE_MACHINE, FILE_CONTENT, FILE_UNREADABLE, WINDOWS_PART_MISSING, PATH_TOO_LONG, FILE_FOREIGN } Problem;

typedef struct {
    Problem problem;
    wchar_t file[TEXT_MAX]; /* relative to the root, or the name of the Windows part */
} Finding;

/* Every file: there, the size, the SHA-256; every part of Windows that the programs name: there. */
Finding check_program(const wchar_t *root);
/* strays.c: a program or library that is not among the names (UTF-8, with '/'). */
Finding find_stray(const wchar_t *root, const char *const *names, size_t count);
const char *problem_name(Problem problem);
