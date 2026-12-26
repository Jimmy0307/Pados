/* SPDX-License-Identifier: AGPL-3.0-only */
/* The check of the program folder against the list that the build wrote (pados-files.txt). Needs only Windows itself. */
#pragma once
#include <windows.h>

#define TEXT_MAX 1024
#define LIST_NAME L"pados-files.txt"

typedef enum { SOUND = 0, LIST_DAMAGED, FILE_MISSING, FILE_SIZE, FILE_MACHINE, FILE_CONTENT, FILE_UNREADABLE, WINDOWS_PART_MISSING, PATH_TOO_LONG, FILE_FOREIGN, FILE_BUSY } Problem;

typedef struct {
    Problem problem;
    wchar_t file[TEXT_MAX]; /* relative to the root, or the name of the Windows part */
} Finding;

/* Every file: there, the size, the SHA-256; every part of Windows that the programs name: there. */
/* flush: also write every file out to the disk, before a version that works makes room for it. */
Finding check_program(const wchar_t *root, BOOL flush);
/* The text of the list, to be freed, or NULL. Nobody has checked it. */
char *read_list(const wchar_t *root, DWORD *size);
/* strays.c: a program, library or script that is not among the names (UTF-8, with '/'); names gets another order. */
Finding find_stray(const wchar_t *root, const char **names, size_t count);
/* How often a file or folder that another program uses is tried, each half a second: ten seconds for a start, which looks twice
 * and shows nothing meanwhile; launcher.c makes it thirty for the setup, which shows its progress. */
extern int tries;
extern BOOL in_use; /* switch.c: a folder or file could not be moved because a program uses it, or this account may not */

/* switch.c. name (TEXT_MAX) = what could not be moved. */
typedef enum { SWITCHED = 0, NOT_SWITCHED, HALF_SWITCHED } Switched; /* NOT: the version before is whole. HALF: setup.pending stays. */
Switched make_switch(const wchar_t *root, const wchar_t *folder, wchar_t *name);
BOOL undo_switch(const wchar_t *root, wchar_t *name); /* also when there is nothing to undo */
BOOL switch_waits(const wchar_t *root);               /* was one interrupted? */
/* links.c: no junction or link in the folders of PADOS any more, so that deleting them deletes nothing else; or only in the folder
 * that is given, so that writing into it writes nowhere else. */
BOOL remove_links(const wchar_t *root, const wchar_t *folder, wchar_t *name);
/* free.c: FALSE when another program uses a file of PADOS, also after waiting; name = the file. folder: only that one, and no waiting. in_use is then TRUE. */
BOOL nothing_used(const wchar_t *root, const wchar_t *folder, wchar_t *name);
/* locks.c: only one process at a time moves folders. INVALID_HANDLE_VALUE: another one still does. */
HANDLE lock_folders(const wchar_t *root);
HANDLE take_file(const wchar_t *path); /* the same for one file, without waiting */
BOOL folders_locked(const wchar_t *root); /* or the computer was switched off meanwhile */
BOOL caller_lives(void);                  /* is the setup still there that started this program? */
/* names.c: can the private PostgreSQL work in this folder, or can it not read its name? */
BOOL postgres_can_read(const wchar_t *path);
/* record.c: install.txt. Folders end with a backslash. */
BOOL as_folder(const wchar_t *text, wchar_t *folder);
Problem check_record(const wchar_t *root); /* SOUND, or no data folder is known for sure */
BOOL find_home(const wchar_t *root, wchar_t *home);
/* halt.c. left (TEXT_MAX) = what still runs. */
typedef enum { HALTED = 0, HALT_BUSY, HALT_LEFT } Halt; /* BUSY: another command (an update, a backup) is at work; nothing was done */
Halt halt_program(const wchar_t *root, wchar_t *left);
const char *problem_name(Problem problem);
