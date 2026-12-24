# P0: "pythonw.exe - Bad Image", 0xc000007b, in the Windows setup acceptance (2026-12-24)

Status: cause proved, fixed. The proof on this computer is in the last section. The run on a second, clean Windows is open.

## What happened

During an acceptance run of the setup program, Windows showed this window and waited for a click:

> pythonw.exe - Bad Image: ...\package\runtime\python\python312.dll is either not designed to run on Windows or it contains an error.
> Error status 0xc000007b.

The setup (and once the uninstaller) waited behind the window without a limit. A person had to choose OK, several times (events
"Application Popup" 26). The run was the step "a damaged program is repaired, never while it runs" of
`packages/installer/acceptance/hard_cases.py`.

## The file was damaged on purpose

The test cuts `python312.dll` to 1,000 bytes to see whether the setup repairs it. The released file is good: an audit of its own compared
all 61 native files of the runtime with the official archive of python-build-standalone (release 20261003, CPython 3.12.15, SHA-256
`6fba7f2ae506facf41d457ea8293c7497910a675c69a4e954875169410a50402`). All are x64, whole and equal, also in the installed copy. So this was
not a wrong Python, a mix of 32 and 64 bit, or a damaged package.

The defects are in what PADOS did with a damaged file. A full disk, a disk error or a virus scanner can damage a file as well.

## Real defects

| # | Defect | Effect |
|---|---|---|
| 1 | The setup, the uninstaller and the shortcuts started Python without a look at the files | Windows' own message, in the words of Windows, with no way to repair |
| 2 | The setup tried to switch that window off in a way that has no effect (below) | a silent setup waits for a click |
| 3 | The setup waited for its children without a limit | it can hang for ever |
| 4 | New files were copied over the place of the old ones and not checked | a half copy could be started; two setups could mix |
| 5 | The test had no guard for windows and no limit | a click by a person let it pass |
| 6 | `greenlet` needs `msvcp140.dll`, which the package did not have. The build took every DLL in System32 of the build computer for a part of Windows | on a clean Windows this module does not load; the optional search engine needs the DLL, too |

## Cause of defect 2

`pados.nsi` called `SetErrorMode(0x8003)`. A child inherits that mode, **unless** it is started with `CREATE_DEFAULT_ERROR_MODE`. The
commands `Exec` and `ExecWait` of NSIS 3.12 always set this flag (`Source/exehead/util.c`, `myCreateProcess`). Reproduction with a cut DLL
and the same parent mode:

| Start | Window of Windows | Result |
|---|---|---|
| `CreateProcess` without the flag | none | ends at once with 0xc000007b |
| `CreateProcess` with `CREATE_DEFAULT_ERROR_MODE` | yes (event 26) | hangs |
| NSIS `ExecWait` | yes (event 26) | hangs |
| `CreateProcess` without the flag, again | none | ends at once with 0xc000007b |

## Why the earlier statement was wrong

The report of the review before this said that the setup repairs a damaged installation "unattended". The run had passed, but only because
somebody had closed the windows. The evidence held exit codes, not the time waited or the windows. The statement is withdrawn. It is
true only since the guard below watches every step.

## Fix

1. **Check before every start.** `PADOS.exe` and `pados-run.exe` are small C programs that need only Windows. They compare presence, size,
   SHA-256 and machine type of every file with the list of the build and look for the Windows DLLs that the programs name. Only then
   Python or Node.js starts, without the flag above, in a job object with a time limit. A program or library in the folder that is not in
   the list is refused, too: Windows would load a `version.dll` beside `python.exe` before its own. Every door uses them: setup, uninstaller, Start menu,
   sign-in, `pados.cmd`, the ZIP. No cache, so every change is noticed.
2. **The setup checks first and replaces after that.** It copies into a new folder, checks it, moves the old folders aside and the new ones
   in, and goes back if that fails. A lock refuses a second setup.
3. **Copies.** The command line checks the runtime in the data folder and makes a damaged copy again. The development factory does the same
   with its copy of Python.
4. **Limits.** Every wait on a child in the setup, the start programs, the launcher and the command line has a limit and ends only its own
   processes. A command that a person types in the terminal has none.
5. **Build.** Every import (also delay-load) must be in the package or on an explicit list of DLLs that every Windows 10 and 11 x64 has.
   `msvcp140.dll` now comes from the pinned Visual C++ runtime component. Digests are compared from the archives to the installed folder.
6. **Tests.** A guard watches the event log and the windows of its own processes; one error window fails the run and names the file.

## Findings of the trial runs after the fix

The new acceptance failed four times before it passed. What was changed, and why no change is a loosening:

| Trial | Failure | Change |
|---|---|---|
| 1 | Two test modules of `greenlet` did not import: they need `objgraph`, a test tool that is not shipped | These two native files are loaded directly, without the package of tests around them. Before, all other native files were imported and these two were a failure; now all of them, these two included, must load |
| 2 | `AudioDevProps2.dll` was loaded in Python from a folder that is neither of PADOS nor of Windows. It belongs to A-Volute Nahimic, the sound driver of this computer, which puts it into nearly every process (browsers, terminals, Explorer) | A foreign DLL passes only if **both** hold: no native file of PADOS has or names a file of that name, and a process that is not of PADOS has the very same file loaded at that moment. Its name is written into the evidence. Every other foreign DLL fails; tests cover both sides (`test_loaded_modules.py`) |
| 3 | `msvcp_win.dll` in System32 was taken for the Visual C++ redistributable, because the rule looked for names that begin with `msvcp` | The rule now names the redistributable files (`msvcp1..`, `vcruntime1..`, `concrt1..`, `vcomp1..`, `vccorlib1..`, `mfc1..`, `python3..`) and leaves out names that end in `_win.dll`, which are parts of every Windows. `msvcp140.dll` from System32 still fails; a test covers it |
| 4 | After a damaged program was uninstalled, the setup refused to install again: the uninstaller file was still in the folder | A defect of the product, not of the test: the setup now accepts a folder that holds only what a PADOS setup or uninstaller left. A folder with any other file is refused as before; tests cover both |

One more failure was seen once and could not be repeated: a setup refused to work a moment after an uninstallation (one setup in one
test run; then 60 of 60 and four more test runs without it). A silent refusal gave no reason at that time. Now it writes the reason to
`%TEMP%\PADOS-setup.log`, and the two steps where a virus scanner can hold a file for a moment (the lock and the uninstaller file) are
tried again for some seconds. That a scanner was the cause is an assumption.

## Limits that stay

- If `PADOS.exe` or `pados-run.exe` itself is damaged, Windows shows its own message when a person starts it: no program can check itself
  before it runs. The setup and the uninstaller have a copy of their own and are not affected.
- The list finds damage. It is no protection against a program that runs under the same account and can rewrite the list.
- The programs are not signed.
- A copy that failed or was killed stays in `new-<build>` in the program folder. The same setup uses it again; it is not deleted by another
  setup or by the uninstaller.

## Proof
