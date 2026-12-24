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
/* flush: also write every file out to the disk, before a version that works makes room for it. */
Finding check_program(const wchar_t *root, BOOL flush);
/* strays.c: a program, library or script that is not among the names (UTF-8, with '/'); names gets another order. */
Finding find_stray(const wchar_t *root, const char **names, size_t count);

/* switch.c. name (TEXT_MAX) = what could not be moved. */
typedef enum { SWITCHED = 0, NOT_SWITCHED, HALF_SWITCHED } Switched; /* NOT: the version before is whole. HALF: setup.pending stays. */
Switched make_switch(const wchar_t *root, const wchar_t *folder, wchar_t *name);
BOOL undo_switch(const wchar_t *root, wchar_t *name); /* also when there is nothing to undo */
BOOL switch_waits(const wchar_t *root);               /* was one interrupted? */
/* links.c: no junction or link in the folders of PADOS any more, so that deleting them deletes nothing else. */
BOOL remove_links(const wchar_t *root, wchar_t *name);
/* halt.c: TRUE when nothing of this installation runs any more. */
BOOL halt_program(const wchar_t *root);
const char *problem_name(Problem problem);
