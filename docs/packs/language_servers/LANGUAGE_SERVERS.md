# Language servers: definitions, uses and problems

Two kinds of work ask a language server of this computer about the files of a project:

| Kind | You give | You get |
| --- | --- | --- |
| **Find where a name is defined and used** (`CODE_NAME_PLACES`) | server, file, line, the name on that line; the character in the line when the name stands there twice | `name-places.md`, `name-places.csv`, `result.json` |
| **List the problems a language server reports** (`CODE_PROBLEMS`) | server; folders or files (optional) | `problems.md`, `problems.csv`, `result.json` |

Every result has file, line and column (both from 1, in characters), the name and version of the server, the SHA-256 of the files that were
looked at, and a list of what was not. PADOS is not an editor: it changes no file, renames nothing and applies no suggestion of a server.

## Allow a server

PADOS brings no language server and installs none. Install one yourself, then allow it at a terminal:

```bash
npm install -g pyright
pados language-server allow pyright
pados language-server list
pados language-server remove pyright
```

`allow` needs a person at the terminal before it does anything. It finds the installed npm package (never in the current folder or in the checkout around it), copies it with its Node.js under the PADOS home, tests the copy in
the sandbox with a small example and asks you to type its name. `--folder` names the package when it is not found. An update of the installed
package changes nothing for PADOS until you run `allow` again. An approval names version and SHA-256; when you allow another version
afterwards, the step is refused and you ask again. The list is in `language-servers.json` (setting `PADOS_LANGUAGE_SERVERS`). When PADOS
runs from its source, copies and list are in `runtime/local` of the checkout instead.

| Name | Reads | Needs |
| --- | --- | --- |
| `pyright` | `.py`, `.pyi` | Pyright 1.1.390 or newer, Node.js |
| `basedpyright` | `.py`, `.pyi` | basedpyright 1.28.0 or newer from npm, Node.js |
| `typescript` | `.ts`, `.mts`, `.cts`, `.tsx`, `.js`, `.mjs`, `.cjs`, `.jsx` | TypeScript 7 or newer, whose `tsc` is a language server itself |

### Not offered, and why

- **typescript-language-server** starts `tsserver` as a second Node.js program. In a Windows container Node.js cannot start one, because its
  pipes are not allowed there. TypeScript 7 answers the same questions without it.
- **clangd** needs the compiler commands of the project. Without them it reports wrong problems, and with them the project decides what is read.
- **gopls** calls the `go` program for everything, which needs the whole Go installation and the downloaded modules.
- **rust-analyzer** calls `cargo`, and without build scripts and macros, which are programs of the project, much of a crate stays unknown.

These four reasons come from how the programs work. Only the first was tried in the sandbox.

## What a server can reach

It runs only in the sandbox of the development factory: AppContainer and Job Object on Windows, namespaces and a cgroup on Linux. No network, 128 programs
at a time, 4 GiB of memory, 300 seconds, and every program it started is ended. Without a working sandbox nothing runs. On Linux each **thread** counts as a
program. TypeScript 7 starts more of them on a computer with more processors: on 32 processors it needs more than 24. When a server says that the system
refused it another one, the result or the refusal names this limit.

What a run leaves is removed before the next one. A program can close a folder so that only an administrator can open it. Such a folder stays,
does not stop new work, and is tried again each time. When more than 8 of them stay, nothing runs until they are gone, because each may be large;
the message names the full path of the first and what to do. Every try removes a part, also of folders that lie thousands deep in each other, and no
folder uses the time of the others. Do not use `icacls /T`: it also changes files behind a junction. `rd /s` fails on very deep folders.

- It sees a **copy** of the source files of its language: at most 4,000 files, 64 MiB and 2 million lines together, 1 MiB each. The copy is compared afterwards; when it was
  changed, or a file was added, the answer is thrown away.
- It never sees `.git`, hidden folders, installed packages (`node_modules`, virtual environments), links, files that are not UTF-8, files with text shaped
  like a key, or **settings of the project** (`pyproject.toml`, `pyrightconfig.json`, `tsconfig.json`). Settings can name plugins and programs.
  PADOS uses fixed settings, so a result can differ from the one in your editor.
- Its answers are not trusted. Length, depth and number are limited, and requests of the server are answered from a closed list; a request to
  edit is refused. A place counts only when it is one of the copied files. A place in the library of the server is shown as "outside of the project" and
  not read; any other place is not named. Control characters and characters that turn the direction of text are shown as codes.

## What a result says about itself

"Complete" means: every file that should be looked at was looked at, and the server finished. Otherwise the request ends as "partly done" and the report
begins with what was not finished: files left out, the time was over, the server ended, the list was too long, or the answer still changed.

- A server may answer before it has read the whole project. PADOS opens every file that holds the name (at most 500; more is said), waits until the server is quiet, and accepts
  an answer only when it comes twice in a row.
- For problems, every file is asked twice, because a server can say more after it has seen the others. Files for which the time was too short are
  counted, and of two different answers the later one is shown.
- The name must be one identifier, such as `total`. `p.total` and `total(4)` are refused, because a server is asked about one place in the line.
- Uses outside of the project, for example in the library of the server, are counted and listed without being read.
- A linked folder is not followed and makes the result "partly done", like a linked file.
- A file with a second name (a hard link) is left out and named, because it can be a file from outside the project. Some copy
  and backup tools make them. If it belongs to the project, replace it with a copy of itself.
- **Other places with this name** lists the same word in files where the server did not link it: comments, texts, another thing with this name, or a use that
  the server could not see, such as `getattr`.
- **Files that use packages which were not looked at** keeps apart the problems of files with an import that was not found. Installed packages are not
  given to the server, so those messages may be no mistake of the project.
