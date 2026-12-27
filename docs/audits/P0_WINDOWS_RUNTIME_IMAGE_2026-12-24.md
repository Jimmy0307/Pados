# P0: "pythonw.exe - Bad Image", 0xc000007b, in the Windows setup acceptance (2026-12-24)

Status: **closed for commit 692006f** (`692006fae8c6f90efcb634bb450dddb50c3f5bce`), and before for 6f418f1, 3cdf5a3 and c00412e. The cause is proved and changed. The
complete acceptance passed for these commits on the development computer and on a hosted Windows Server. See [the runs](#the-complete-acceptance-runs),
[the twelve points of the order](#the-twelve-points-of-the-order) and [what is not covered](#not-covered).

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

**Correction.** An earlier version of this document said here that the acceptance "failed four times before it passed". That was wrong.
Until the correction was written, no run of the acceptance with the new damage steps had passed as a whole; see
[the runs](#the-complete-acceptance-runs). The four trials below ended at the failures that the table names. What was changed after
each, and why no change is a loosening:

| Trial | Failure | Change |
|---|---|---|
| 1 | Two test modules of `greenlet` did not import: they need `objgraph`, a test tool that is not shipped | These two native files are loaded directly, without the package of tests around them. Before, all other native files were imported and these two were a failure; now all of them, these two included, must load |
| 2 | `AudioDevProps2.dll` was loaded in Python from a folder that is neither of PADOS nor of Windows. It belongs to A-Volute Nahimic, the sound driver of this computer, which puts it into nearly every process (browsers, terminals, Explorer) | A foreign DLL passes only if **both** hold: no native file of PADOS has or names a file of that name, and a process that is not of PADOS has the very same file loaded at that moment. Its name is written into the evidence. Every other foreign DLL fails; tests cover both sides (`test_loaded_modules.py`) |
| 3 | `msvcp_win.dll` in System32 was taken for the Visual C++ redistributable, because the rule looked for names that begin with `msvcp` | The rule now names the redistributable files (`msvcp1..`, `vcruntime1..`, `concrt1..`, `vcomp1..`, `vccorlib1..`, `mfc1..`, `python3..`) and leaves out names that end in `_win.dll`, which are parts of every Windows. `msvcp140.dll` from System32 still fails; a test covers it |
| 4 | After a damaged program was uninstalled, the setup refused to install again: the uninstaller file was still in the folder | A defect of the product, not of the test: the setup now accepts a folder that holds only what a PADOS setup or uninstaller left. A folder with any other file is refused as before; tests cover both |

One more failure was seen once and could not be repeated: a setup refused to work a moment after an uninstallation (one setup in one
test run; then 60 of 60 and four more test runs without it). A silent refusal gave no reason at that time. The review below found that the uninstaller did not report a file that it could not delete, and that a refusal did not name the
foreign file. Both are fixed. But tests that hold `setup.lock`, `pados.ico` or `install.txt` for two seconds pass on the old build as well,
so they do not reproduce the refusal. The second review found the best candidate (N2 below): one way out of the setup wrote no reason,
and it was taken whenever Windows did not answer which programs run. A test that makes this answer fail reproduces such a refusal. **It
is not proved that this is what happened that one time**, because nothing was written down then.

## What the independent review of bbab76a found

The first build that had all of the above (commit bbab76a) was reviewed and refused. The check itself held; the exchange of the folders,
the stopping of a damaged installation and the CI job did not. The acceptance run on that build failed, too (last row).

| Finding | What was wrong | What it is now |
|---|---|---|
| H1 | After a failed exchange of the folders, every folder `<name>.old` went back into place, also the half-deleted rest of an earlier upgrade. It could replace a program that worked | `launcher/switch.c` does the exchange by renaming only. `setup.pending` names what this very exchange moves; older leftovers are put aside first. A kill after each single step, forth and back, and a held file in each part leave a complete version that starts. A person who starts PADOS after a killed setup gets the version before without another setup |
| H2 | With one changed file, a PADOS that was running could be stopped by nobody: every way to stop led through the check. So it could be neither repaired nor removed. **The acceptance test hid this: it wrote the good file back before it stopped PADOS** | `launcher/halt.c` stops it without Python, Node.js or `pg_ctl`: the server is asked to end, other programs of this installation are ended, and the database gets the usual signal for an orderly shutdown. It works from the Start menu, the terminal, the setup and the uninstaller. The test leaves the file damaged until the setup repairs it |
| H3 | On a clean CI computer NSIS was not there yet, so all tests of the setup were skipped, and the job stayed green | The tools are fetched first; `required_tests.py` fails the job when one of these tests was skipped or a file had none |
| M1 | A left `setup.lock` stopped the next setup; failed deletions of the uninstaller were ignored | Both are handled; the uninstaller tries again, names what stayed, returns 2 and can be repeated. A later test run showed the same for an entry of the Start menu that was held; it is in the same loop now |
| M2 | `pados down` said "stopped" and left the database running when the runtime was damaged | It stops the database by itself, or says that it still runs |
| M3 | The second foreign library of the same name was not put aside, and nobody checked the folder after the exchange | Each gets a name of its own; the folder is checked in its place, and a bad result takes the exchange back |
| M4 | The guard looked only for error windows that name the folder of the test. The window for a missing DLL names only the program | Such a window counts when the test had just started a program of that name which never got to work. Other runs are told apart by their folder, or because no such program was started here (`acceptance/popup_events.py`). One test shows a real window |
| M5 | The evidence was not kept when the acceptance failed | It is written after every step and always uploaded |
| M6 | Deleting an old folder went through a junction in it and deleted the files behind it | `launcher/links.c` takes away links first; if that fails, nothing is deleted |
| Low | Search order for DLLs in the start program; an error while reading a folder counted as "nothing found"; the check had no limit; scripts (`.pth`, `.py`) beside Python were not looked at; new files were not written out before the old ones went; the limit of a start could end a healthy server | All changed, each with a test except the first two and the writing-out |
| Own acceptance | A start that was ended at its limit was reported as ended while a `python.exe` of it still ran | See below |

30 of the new tests fail on bbab76a and 4 end in an error there, because the file that they test did not exist. Tests that also pass there
are the ones that hold a file for a moment (above), and checks of behaviour that was right before.

### The process that was still there after the limit

Two explanations were possible: the process was started outside the job, or the job had ended it and Windows was not done yet. The exit
code tells them apart, because a job gives its own code (42) to every member that it ends. In 36 starts of the build bbab76a that were
ended after 1 to 3 seconds, all 124 processes ended with 42. So none was outside the job. The child is also put into the job before
its first instruction. In two of the 36 a process (`node.exe`;
`python.exe` in the acceptance) was still there when the start program came back: it had waited for its own child only.

A first fix waited until the job counted no more members. The test `test_the_limit_ends_the_whole_job_before_it_is_reported` showed that
this is not enough: the job no longer counts a process that Windows is still taking away. Now the job takes no new member, the start
program holds a handle of each one, ends the job and waits for every handle. The test uses a grandchild whose end takes long; it fails
on bbab76a and with the first fix.

## What the second independent review found (8324c50)

It closed all points above and found a new one of high weight. All of this is changed. 23 of the new test cases fail on 8324c50. These pass
there, too: the one that kills the real setup and lets a start and a second setup work (the same with the start program alone fails, so
the defect needs the right moment), the one for 6 (the log was right, only the window was wrong; the script is checked instead) and the
one for 7.

| Finding | What was wrong | What it is now |
|---|---|---|
| N1 | Only the setup itself held a lock. When only the setup was killed, the program that it had started went on moving folders, while a start or a second setup moved them back: a mixture of two versions, without a note that something is unfinished. The older test killed both programs, so it could not see this | Whoever moves folders holds `setup.switch` open (`launcher/locks.c`). Others wait up to 30 seconds, then refuse with a reason and change nothing. A move whose setup has ended does not begin. Tests kill only the setup and let a start and a second setup work at the same time |
| N2 | One silent way out: "still running" was also assumed when `guard.ps1` gave no answer, for example because one unrelated process could not be read | One such process no longer ends the guard; without an answer it is asked once more; its answer is in the log. A test reads the script: no way out without a line in the log |
| 1 | A `setup.pending` that could not be deleted was ignored, and the next start took a successful setup back | The setup tries for 10 seconds, then restores the version before and says so |
| 2 | Stopping a damaged PADOS ended an update, a backup or a restore that was at work | It takes the lock that these commands take, and answers `PADOS_BUSY` |
| 3 | `pados --json down` did not stop a damaged PADOS | It does. (An undamaged PADOS does not accept an option before the command, and says so) |
| 4 | A program that may not be ended (started as administrator) was left out, and the answer was "stopped" | The answer is 48 and names the program |
| 5 | `install.txt` was written in place. Cut short, it named no data folder, and PADOS started with the usual one | It is replaced in one step and has a last line `complete=yes`. Without that line nothing starts; the setup takes the data folder from the registry, or asks for it |
| 6 | The message about too long a data path showed the size of a leftover folder | The text is made first |
| 7 | On a disk without hard links (FAT32, exFAT) `PADOS.exe` is away for a moment during an upgrade | Stated in the guide; the setup repairs it. Tested by taking the hard link out of the program, not on such a disk |
| 8 | Unpacking into an unfinished copy went through a junction in it | Links in that folder are taken away first |
| 9 | CI did not keep the logs of a failed acceptance | It uploads them, with the log of the setup |

The acceptance run of 8324c50 itself failed at the first start. The product had worked; the test program had not: two of its threads
shared the answers of `psutil.process_iter`. `acceptance/processes.py` asks each process itself.

## What the third independent review found (52b325d)

It closed the points above and named four smaller ones. All are changed, each with a test that fails without the change.

| What was wrong | What it is now |
|---|---|
| A `setup.switch` that is a folder, read-only, or held by another program led to "a setup is at work" after 30 seconds, each time, and PADOS could not even be stopped | A read-only file is taken as the lock. A folder of that name cannot be a lock: PADOS starts and stops as usual, and only what must move folders is refused, at once. When the file is held, the message names it, and stopping works without it. The setup and the uninstaller name the file, too, instead of "another setup". The same is true for `setup.lock` |
| Stopping a damaged PADOS did not ask for `state\data-work.lock`, which is all that a backup has when it was started from the pages | It takes that lock, too, and answers `PADOS_BUSY` when it stays taken for 30 seconds |
| When the acceptance reached the time limit of its CI step, its logs were lost | `run.py --limit MINUTES` keeps the logs, the evidence and the place where it was, and ends by itself. CI: 80 minutes in a step of 90 |
| A start that was comparing files when a setup began and was killed could report damage that was none | Damage counts when it is found twice, and each time the locks and `setup.pending` are looked at first |

## The complete acceptance runs

| Commit | Result | Cause |
|---|---|---|
| 0b0a15a | failed at step 6 of its list | the update ended by itself before the moment at which the test wanted to kill it. When the step was repeated, PADOS said only "an unexpected internal error". The likely cause is that Windows refused a rename while another program held the file: the test for that was red, and after 28a46dc, which tries again, the step passed. The refusal itself was not recorded |
| bbab76a | failed at step 12 | product: a process was still there after the limit (above) |
| 8324c50 | failed at step 6 | test program: two threads shared the answers of `psutil` (above) |
| 639fb3a | failed at step 1 | test program: it had the names of the newest migrations fixed. It now reads them from the package |
| 26be59d | failed at step 18 of 24 | test program: "every kind of damage through every door" stops PADOS and left it stopped, and the next step asked the server |
| 18b2b2d | 24 of 24 passed | not the accepted commit: a review found two errors in it that no step looked at (below) |
| 9bb6455, first run | failed at step 24 | tests of another agent wrote into the data folder of this account's own PADOS during the run. The comparison was right |
| 9bb6455, second run | 24 of 24 passed | nothing else at work; 2,175.5 s |
| 9bb6455, three at once, first attempt | one passed, two refused at step 3 | the folder names of the two runs gave data folders of 112 and 104 characters. The setup allows 99 and said so before it wrote anything |
| 9bb6455, two more beside the one that passed | 24 of 24 passed, both | the three overlapped but did not start together, so they are no proof of "three at once" |
| ef9d7b5 | stopped by hand in the first start | the hosted run had just shown that the acceptance used a command that PADOS no longer has (below) |
| 9ab701f, five local runs and one hosted | 24 of 24 passed, all six | **not accepted**: in the separate test after them, three released setups at the same moment on one folder all refused and left a half-made installation ([defect 3](#defect-3-setups-at-the-same-moment)) |
| 08298b2, complete run and hosted run 51685515527 | 25 of 25 passed, both | see the next line |
| 08298b2, three at once | 25 of 25 passed twice; the third passed 23 and **failed** at "portable ZIP" | **not accepted**: [defect 4](#defect-4-two-pados-that-start-at-the-same-moment) |
| c00412e, complete run | 26 of 26 passed | plain English folder, no other acceptance at work; it built the older and the broken version itself; 2,708 s; evidence `9c0eebf903627192c3454b7db052ec211891a298c94b8e9019ea216c907b42b6` |
| c00412e, three at once, first | 26 of 26 passed | folder with blanks, data folder of 96 characters; 2,608 s; evidence `28f85b8b94adea73ec6cf3f1f4e1ed1cea231af6399bea29a9a2fc3adeeaa65b` |
| c00412e, three at once, second | 26 of 26 passed | folder with Chinese characters; 2,575 s; evidence `e0d13846e2fc551183df8848b8a61c534f56c8581f3faa31ebf0a0c4e19d1580` |
| c00412e, three at once, third | 26 of 26 passed | folder with Chinese characters and blanks, data folder of 97 characters, the longest that is allowed; 2,624 s; evidence `e8a31df1f609a290d3758c756f6ea75567db7e7b802f56bcbf1ec8c5fbae7f8a` |
| c00412e, letters that no code page here knows | 26 of 26 passed | folder with Thai and Korean letters; 3,163 s; evidence `c5317d5f8b0b1fa1b574fb45ae7b416f9247609b10f03a00b12a9eb8163f3935` |
| c00412e, hosted Windows Server (build 26100), run 51702252642 | 26 of 26 passed | standard account without administrator rights; built there from the same commit; 1,436 s; evidence `fcdc2a8346ae65eb49ccfffbe62e5feb9bcedd8967e2774e9850a4da9e8e2957` |
| c3f3931, complete run and three at once | 28 of 28 passed, all four | **not accepted**, see the next line |
| c3f3931, Thai and Korean letters | **failed** at step 20 | [Defect 7](#defect-7-a-program-that-reads-the-new-copy). Who held the file is not known |
| 7c48f64, complete run | failed at step 10 of 28 | product: `pados down` ended the server first and met the lock of work on the data only at the database, so a stop that had to be refused had already stopped PADOS. Fixed in 2f98b5c and 539007f: the locks are taken first |
| 3cdf5a3, complete run | 28 of 28 passed | plain English folder; it built the older and the broken version itself; 2,813 s; evidence `0692c06045e4fe9fc56cd61f2a28e7316fe230c94fe3229229466bc7dd03ae07` |
| 3cdf5a3, three at once, first | 28 of 28 passed | folder with blanks, data folder of 96 characters; 2,710 s; evidence `0801108c0c68bee650d1819b390cb53ea857a5eb4daa0a407a35912c968a0497` |
| 3cdf5a3, three at once, second | 28 of 28 passed | folder with Chinese characters; 2,732 s; evidence `59e86c1adf32a2aab4f6af895fdbec52606481fa169a8d439d70522ec61fd5a5` |
| 3cdf5a3, three at once, third | 28 of 28 passed | folder with Chinese characters and blanks, data folder of 97 characters, the longest that is allowed; 2,756 s; evidence `2e1aa62ade1e86ccbb99ba5d599fb4c295be25e4606b941ac09f8ad7ed5ba42d` |
| 3cdf5a3, letters that no code page here knows | 28 of 28 passed | folder with Thai and Korean letters; 2,536 s; evidence `4529ca990255005bac537e1f9c4e58f7d52046b401cc0bb60c7580c1cdda46c8` |
| 3cdf5a3, hosted Windows Server (build 26100), run 51854719858 | 28 of 28 passed | standard account without administrator rights; built there from the same commit; 2,167 s; evidence `62574186bcfccf461d3c3742eab21073a2a459eedb1f5c5cc42e7e567892ba40` |
| 6f418f1, complete run | 28 of 28 passed | plain English folder; 2,979 s; evidence `0e92b95d6380f86e8efef57301cf30510b89f09ae9ff6670e846af71e0dd7d5f` |
| 6f418f1, three at once | 28 of 28 passed, all three | blanks; Chinese characters; both, with the longest data folder; 2,931 to 2,980 s; evidence `2e09cb083a7575e85d0c23e836800852d5e3de974f46fc1d2cc09c052b28200d`, `27025a2a76f32bd41743eac4cd3f3ea563261357aaaadb0c398086cc87f2c9a4`, `042fb9996e5039f1487f500f629ed1f78c990b8cddfd612ff88538bfdaaa7a75` |
| 6f418f1, Thai and Korean letters, first | **failed** at step 20 | the acceptance itself: it could not write its damage into a `node.exe` that Windows still had mapped. Changed in the acceptance (e73b535e), no file of the product; evidence `559bc13e5366b8599e2a0d4ab122e299aafc1f0033e1c0427bb0459269a4fe30` |
| 6f418f1, Thai and Korean letters, second | failed at step 3 | the name given to the run made the data folder longer than the 97 characters that are allowed; the setup refused it, as it should; evidence `0d06033d02ae3d96314c9c7a4850efccf501f4f6a47fe39e04dcb275ef822d96` |
| 6f418f1, Thai and Korean letters, third | 28 of 28 passed | the same setup, the acceptance of e73b535e; 2,812 s; evidence `08d4514e74e447dff3ab96897f9a2fbc09e350ac1171ded2f6e02076dd408c15` |
| 6f418f1, hosted Windows Server, run 51927373285 | 28 of 28 passed | standard account without administrator rights; built there from the same commit |
| 304d937, hosted Windows Server, run 52040360366 | the acceptance was not reached | two tests of the setup failed before it, both faults of the tests: `WScript.Shell` cannot save a name with Chinese letters on an English Windows, and a program that Git Bash starts as administrator has `SeRestorePrivilege` switched on, so a rule that forbids a deletion did not hold. Both shown on the hosted Windows (run 52054122646) and changed in 9b5c0f7 |
| 9b5c0f7, complete run | stopped by hand in step 1 | the hosted export check had just taken the name of a variable in a test helper for a secret; no secret was there. Changed in 781019d |
| 781019d, complete run | **failed** at step 25 of 28 | the acceptance: it still asked that the uninstaller deletes the data and only then finds a file in use. Since 73c4f665 it looks first and touches nothing. The message was true: the data was there until the clean-up of the acceptance deleted it. **The criterion was changed** in 692006f, to two cases: a file in use from the start leaves data and keys whole; a file taken while the data goes is named, and the data is said to be deleted |
| 692006f, complete run | 28 of 28 passed | plain English folder; it built the older and the broken version itself; 3,164 s; evidence `97b1df1cf35c73fde534c71f589a5cbdc3a88d48e17fbd4007aaef71ea99dd32` |
| 692006f, three at once | 28 of 28 passed, all three | blanks; Chinese characters; both, with the longest data folder (97 characters); 3,170 to 3,223 s; evidence `c630742494cf3295d06837e64a310ac26c67ed1491480d4cdd94e02187cfc6ed`, `178636bc602f5d48627dc4323b4479dbdf62d933b2357d7b8fbd8d47dbbb9642`, `642d58da80bf81d2ba8fe75e123ddc8b521d562d6db0d32d7be53c976ba9dd0a` |
| 692006f, Thai and Korean letters | 28 of 28 passed | data folder of 97 characters; 2,891 s; evidence `e335196f670844ea4e47718461379eb28ac91a891900547e6600bc8c2cce59bc` |
| 692006f, hosted Windows Server (build 26100), run 52064374427 | 28 of 28 passed | standard account without administrator rights; built there from the same commit; 390 tests of the setup and 84 of the database before it, none failed or skipped; evidence `dfc4b253931e0d64e76ba4d0aab92eec7143568d940c057e4d6a3b5513be5ab6` |

**What the runs of 3cdf5a3 show, and what not.** All five local runs used the one setup of the table under [Proof](#proof), one after the other
in the order above, with no other work on the computer; the three at once started within 27 milliseconds. No step was left out and no run was
repeated. **No run met a file that another program had open**, neither here nor on the hosted Windows. So the waiting for such a program was
not used in any of them; it rests on its own tests. For the same reason these runs do not explain the failure of c3f3931 with Thai and Korean
letters: that stays unexplained.

The three runs at once started within 5 milliseconds of each other and ran side by side for 43 minutes. For c00412e the letters and lengths of
the folders and these times are **not in the evidence files**. They come from the commands of the runs and from the times of the folders that
the runs made; the scripts, the names and a list of these times are kept beside the evidence (`how-it-was-run`), with the record of the
check of `pdfium.dll`. The three runs and the run with Thai and
Korean letters took the older and the broken version for the upgrade steps from the first run; everything else is their own. Other work ran on the computer during all of these runs, and beside the three a few
short checks of the package.

Until 26be59d, the steps after "every kind of damage through every door" had never run in this order, and everything that was said about them before
rested on the single tests of `tests/release_supply_chain`, not on the acceptance. These steps are: damage in the copy in the data folder,
damage at upgrade and uninstallation, two installations with the same data, uninstallation with and without the data, the portable ZIP,
and the comparison of the rest of the computer. Trials of them found an error in PADOS and one more in the test program. PADOS: the
uninstaller of a second installation with the same data kept the data, as it should, but did not stop PADOS before, and then refused to
remove the program because it ran. Nothing was lost; now it stops PADOS first. Test program: to show that the copy in the data
folder is repaired, it used `pados status`. That command starts no Python when PADOS is stopped, so it needs and repairs nothing. The step
now uses a command that does, and a normal start.

## What the first hosted Windows run found (639fb3a)

| Failure | Cause | What it is now |
|---|---|---|
| Three tests of the time limit got no answer from the stand-in program | Not the speed of the computer. The stand-in asked for its own path in the code page of Windows. The hosted Windows has a Western one, which does not know the Chinese name of the test folder, so its child was never started. A name outside the code page gives the same failure here with a limit of 2 and of 20 seconds | The stand-in uses UTF-16. The test folders have a name that no code page knows as a whole. The limit in these tests grows until the stand-in has answered |
| Two tests of a program that may not be ended: it was ended | Probably the privilege `SeDebugPrivilege`, which is on in every program of an administrator account without UAC. With it Windows opens every program. The account here does not have it, so this is not proved | The test starts PADOS without this privilege on every computer |

**The run of c41d1d6** proved these five tests on the hosted Windows and found one more error, in PADOS: the uninstaller answered 0 while
`install.txt` stayed. Another program held the file for two seconds. The folders and the files of the program were deleted in a loop that
waits and checks, but `install.txt`, `install.txt.new`, `pados-start.log`, `uninstall.exe` and the entry for the start of Windows were
deleted once, after it, and nobody looked at the result. On the computer here the file was probably free again by then. Now all of them are
waited for and checked. `install.txt` and `uninstall.exe` go together or not at all, because `uninstall.exe` does not start without the
record. When a file stays, the message and the log name it, the answer is 2, the entry in the list of programs stays, and a second start
finishes. Two files need no second start: `setup.lock` belongs to the running uninstaller and goes with it, and `uninstall.exe` stays when
a script starts it with `_?=`, for a program cannot delete its own file. The tests hold each file until everything else is gone, so they do
not depend on the speed of a computer; with the uninstaller before, they fail here, too.

The start programs have UTF-16 paths everywhere. PostgreSQL does not: it reads its paths in the code page. PADOS gives it the short name of
such a folder, but not every disk makes short names. The setup now asks this before it writes anything (`launcher/names.c`) and refuses
such a folder in words. Trials in a folder with Thai and Korean letters also showed that PostgreSQL is then listed by its short path. The
setup and "stop" understood that, except for a program that runs with other rights; this is changed (`launcher/halt.c`), and the
acceptance test compares long paths, too. The same trials found that an update failed in such a folder with `UPDATE_BACKUP_FAILED`: `pg_dump`
got the path of the backup file and could not open it. Nothing was changed by that update. The dump now goes through a pipe. The limit of a command begins when its program starts; the check of the files before it has a limit of its own.

**Started as administrator**, the setup, the uninstaller and "stop" can end programs that the normal account may not end. PADOS never
switches on a privilege; it has those of the program that started it. It ends only programs with a name of PADOS that run from this very
program folder, or from the runtime in its data folder. This is intended: a person with these rights asked to stop this installation, and a
part of it that goes on running could damage the exchange of the files.

## What the review of 18b2b2d found

| What was wrong | What it is now |
|---|---|
| The uninstaller deletes the data first when that is chosen. If a file of the program then stayed, it said "Your data is not affected". The second start found the program damaged, said that the data is kept, and answered 3. The data was gone | `config\pados.env` is the first file that a deletion takes. Whether it is there says if a deletion has begun, also after a crash. The result (`all` or `part`) is kept in the entry of the list of programs, and every message uses it (`packages/installer/removal.nsh`) |
| "Data kept" was only in a window, and 2 hid 3 | It is in the log in every case |
| A deletion that ended half way was called "PADOS could not be stopped" | It says that a part is deleted and where the rest is; the program stays for a second try |
| `pados key reset` crashed on some damaged forms of `remote.json` and then revoked nothing | Whatever is wrong with that file, the keys of the key file are revoked, and the text says that those of `remote.json` are not |
| `<file>.old` was neither waited for nor known to the next setup, which then refused the folder | Both |
| The entry for the start of Windows was deleted by its name, and also when the uninstaller then refused | Only when it starts this program, and after everything else |

The acceptance step "uninstall with the data" now holds a file of the program while the real data with its database is deleted, reads the
message, and starts the uninstaller a second time.

## What the review of 9bb6455 found

| What was wrong | What it is now |
|---|---|
| The result of a deletion was written only after it. An uninstaller that was killed in between left no word, and the next one said that the data is not affected | "part" is written before the deletion begins and is on the disk by then |
| A data folder that could not be reached (disk or share missing) counted as deleted | `delete-data` answers `NOT_REACHABLE` (5). The program goes, the answer is 3, and the message says where the data was. A folder that is only missing is called missing, never deleted |
| An empty data folder left the credentials of the installation in Windows | They go, when no other installation uses that folder. A missing folder may have been moved: its credentials stay, the answer is 6 (`NOT_FOUND`), and the uninstaller says how to remove them |
| "The rest is still in the folder" was also said when the folder was gone, or when there was data again | It looks at both |
| A part of the data that another installation uses, or that cannot be reached, led to "choose to delete it again" for ever | The program goes and the message says what stays |
| A start entry that cannot be read stayed without a word | It is named |

## What the hosted run of 9bb6455 found

The hosted runner works with an elevated administrator. There 18 tests of the private PostgreSQL failed: `initdb` could not read the file
with its first key. Since 3.12.4 Python writes an access list for mode `0o700` that names SYSTEM, the administrators and the owner. What an
elevated program makes can belong to the group of administrators, and `initdb` gives up that group first. The cause was proven on the
hosted runner by the coordinator, with folders of the three kinds.

- `pados.identity.private_folders` makes these folders now, with a right for the SID of the account. A test refuses mode `0o700` elsewhere.
- What an earlier elevated run left is repaired by one start of PADOS as administrator, from the Start menu or with `pados up`. A review of
  7e65fcb found that the first version advised the setup program for this, and that nothing but `pados init` made the repair. The tests go
  the advised way now, from the refusal to a start that works (`tests/install/test_closed_folders.py`).
- The folder of a new cluster and its key file name the account (and SYSTEM) themselves and need nothing from the folder above.
- `packages/cli/lib/home.js` gives the data folder to the SID, not to a name that `icacls` may not find.
- Not shown on this computer: everything that needs an elevated process. `tests/install/test_folders_of_administrators.py` has these tests.
  They run in the step "Tests of the start programs and of the setup" of `packaging.yml`, which fails when one is skipped.
- The tests with the private PostgreSQL run there under the standard account, like the acceptance, and are counted. As an administrator
  PADOS makes and uses its database, but PostgreSQL then renews no lost password. The answer is `POSTGRES_NEEDS_NORMAL_RIGHTS`, and nothing changes.
- PostgreSQL also cannot read its own programs in a folder that only administrators can open. What the setup makes gets its rights from the
  folder above, so this needs a program folder that was put into such a folder. The failure now names the exit code of `initdb`.
- Trial 51646340790 on the hosted Windows (73fe51c with one changed line in `hosted_run.ps1`) passed 5 elevated tests and 35 tests with the
  private PostgreSQL under the standard account, none skipped. It settles why `initdb` had failed there in a folder named
  "with space 使用者": the test had put the programs into a folder of pytest that only the administrators could open. The same letters in
  the path work on that English Windows, for an administrator and for a standard account. No fault of PADOS. This was a trial: the run of
  the final commit must repeat it.

The acceptance itself could not run there under the account of the runner either, for reasons that are no faults of PADOS: the setup refuses
a folder that other accounts can change (`D:\a`), and a process with administrator rights reads no files on purpose. The workflow now makes
a standard account and runs it there (`hosted_as_standard_account.ps1`). PADOS did not say why an import failed for an administrator; now it
does (`KNOWLEDGE_RUNS_AS_ADMINISTRATOR`, `MCP_RUNS_AS_ADMINISTRATOR`, `pados doctor`).

A window of our own test reached the user of the computer: "python.exe - System Error ... part.dll was not found". The test makes it
on purpose, to show that the guard finds it. But Windows leaves such a window on the screen when its program has ended, until somebody
closes it, and the guard ended only the program. Now the guard closes the window, too, about 1.5 seconds after it appeared (8 of 8 trials),
and the missing file is called `PADOS-TEST-harmless-this-window-closes-by-itself.dll`. A desktop of its own does not hide the window:
Windows shows it on the one of the person.

## What the later hosted runs found

| Run | Failure | What it was |
|---|---|---|
| 51647431473 (73fe51c) | 17 steps passed, then "damage in the data folder's copy is repaired" failed | The acceptance, not the product: the file was repaired, but the step then used `pados secret list`, which a merge had replaced by `pados key list`. `test_acceptance_commands.py` now compares every command of the acceptance with the command line. The help text still named the old command; corrected |
| Trial of the packaging of 9ab701f | `test_data_survives_a_crash` failed | The test: it ended the processes of the database one by one, and one had already ended by itself. Corrected after 9ab701f (ee5d5ed, tests only) |
| 51657998624 (9ab701f) | none | All jobs passed, 24 of 24 steps. Defect 3 was found on the development computer only, after this run |
| 51685515527 (08298b2) | none | All jobs passed, 25 of 25 steps, 241 tests of the setup, 35 with the private PostgreSQL, none skipped. Defect 4 was found on the development computer after it |
| 51702252642 (c00412e) | none | All jobs passed: 26 of 26 steps, 246 tests of the setup and 39 tests with the private PostgreSQL, none skipped |
| 51842939125 (1eb9227) | a test of the acceptance program, `KeyError: 'path'`; the acceptance did not run | The test program, not PADOS: under defect 7, "found on 1eb9227" |
| 51854719858 (3cdf5a3) | none | 28 of 28 steps, 265 tests of the setup and 41 tests with the private PostgreSQL, none skipped |

On the development computer the complete group of setup tests had one failure on ed4068b: `test_a_real_database_is_shut_down_in_order` could
not overwrite `pg_ctl.exe` right after that program had ended. It happened in the preparation of the test. Six repeats passed. Probably
Windows or the virus scanner still held the file; this is not proved. The test now waits for the file for up to 20 seconds.

## Defect 3: setups at the same moment

Three setups that began in the same moment on one folder could all refuse ("files are in use", without a name) and leave an entry in the
list of programs and a part of the files. Cause, from the source of NSIS 3.12 and shown with a probe: a setup makes the name of its
temporary folder with GetTempFileName, deletes that file and then makes a folder of this name. For an account without administrator rights
it also accepts a folder that is there already. Two setups in the same moment can so get the same folder, and the first one that ends
deletes the helpers of the other. The complete acceptance did not see it, because its second setup started later.

Change (08298b2): setups and uninstallers take turns while they make this folder, each keeps its own helper open so that nobody can delete
it, a helper that is missing is named as the reason, and a setup that refuses takes back what it began. `test_windows_same_moment.py`
fails on 9ab701f and passes on 08298b2; "several setups at the same moment" is now a step of the acceptance, with the released file.
Before the change a setup once said "Needs 64-bit Windows 10" on this computer. The same cause is likely, but was not shown.

## Defect 4: two PADOS that start at the same moment

In one of the three complete runs at once of 08298b2 the first start of the portable ZIP failed with `START_FAILED`. The log of the server
says why: Windows error 10048, port 8088 was taken. All three runs had looked at the port and found it free; about five seconds later only
one server could have it. The launcher takes another port only for `PORT_IN_USE`. No data was touched, and a second click would have
worked. The private PostgreSQL had the same gap.

Change (4310bf4): `pados up` says `PORT_IN_USE` in this case, the launcher takes another port, and PostgreSQL looks at its port right before
the start and tries again. A new step of the acceptance starts three PADOS at once with the same ports in their settings. It failed with
the ZIP of 08298b2 in the first try, and it also fails when the three never met at a port. Three first setups at the same moment took
77, 94 and 94 seconds from the click to the running program on the development computer; the three starts after that 17 to 34 seconds.

What the person sees when PADOS had to take another port (read from the code; only the first point is part of the acceptance):

- "Open PADOS" in the Start menu opens the new address by itself, with a new pairing code. Nothing has to be done. Since
  922518d, after c00412e, PADOS also says that the address is a new one.
- A bookmark with the old port leads to the other program, or to nothing. Make a new one; the launcher is the way that always works.
- The browser stays paired: a cookie belongs to the name `localhost`, not to the port. Settings that the page keeps in the browser, such as
  the language, start again, because the browser keeps them for each port.
- A security key stays valid: it is registered for `localhost` without the port, and PADOS accepts the address that it has now.
- With two PADOS of one person at a time, the second one that is opened takes the place of the first in this cookie. Open the first one from
  its own Start menu entry or `PADOS.exe` again to go back to it. No data is lost. (Read from the code, not tried.)
- The port of the Remote console is part of an address that the person chose, so it is never changed by itself. A taken port is named.

## Defect 5: "never started" was taken for "moved"

Found in the evidence of c00412e, by the coordinator. A PADOS that was installed, never started and removed with "delete the data" answered
3 and said that the folder does not exist, that it was not deleted if it was moved, and that keys may still be in Windows. None of that
applied, because there had never been data. No step looked at this answer.

Change (after c00412e): the first start makes entries in the Credential Manager for the data folder. No folder and no entry means that nothing was
there, so the uninstaller says nothing about data and returns 0. A folder that was moved or renamed, with entries in Windows, still gives 3
and the sentence. So it is when `PADOS_HOME` of the account names another data folder of PADOS, which a terminal uses first. **The
sentence is lost, although data can be there, in three cases:** a junction above the data folder now leads elsewhere, so that the entries have
another name; the data was used by a terminal with a `PADOS_HOME` that is no longer set; the moved folder never had an entry. The
answer is 3 also for a second try after an uninstallation that a file in use had stopped, because PADOS cannot be asked any more then.
"Several setups at the same moment" now looks at the answer. The complete acceptance of 3cdf5a3 has this change.

## Defect 7: a program that reads the new copy

The run of c3f3931 with Thai and Korean letters failed at 20:31 on 2026-12-25, at step 20 of 28: `[Errno 13] Permission denied` for
`node.exe`. It was the first access of the test itself to this file in that step, before the file was damaged. The full run and the three runs
at once of the same setup had passed that step. The run asked nobody who had the file open, and the installation was removed at its
end, so **the holder at 20:31 is not known**.

What was tried afterwards, with the same setup:

| Test | Result |
|---|---|
| start, stop, then the five kinds of damage at `node.exe`; 150 rounds in a Thai and Korean folder and 150 in a plain one | 3,900 accesses, none refused. After a normal stop nothing of PADOS stays at the file |
| uninstall, install again on the same path, start, then the step unchanged; 33 rounds in each of the two folders | none refused. DiagTrack, the telemetry service of Windows, read `node.exe` once in each folder, after the very first installation |
| a new installation in a new folder in each round; 7 rounds | DiagTrack read `node.exe` in all 7, during the first start after the setup, and a write was refused with error 32 each time. In 5 it was still named after the refusal, in 2 it had let go. How long it held the file is below about 0.3 s; the question itself takes about 0.1 s |

DiagTrack as the cause at 20:31 is therefore likely, not proven. Scanning in real time by Windows Defender was switched off on this computer.

**What this means for people.** Windows refuses to rename a folder while any file in it is open, whatever the other program shares. With the
released setup and a file held on purpose, the first start and the repair of the copy in the data folder failed after about 2.3 seconds
of waiting; the texts were wrong, and the repair left no copy in its place. This is an error of PADOS and is fixed (`packages/cli/lib/exchange.js`,
`test/held-runtime.test.js`).

The same doors with a file held on purpose, in a folder with Thai and Korean letters: once with the released setup of c3f3931, once with a trial
setup built from the clean commit 9223802 (setup SHA-256 `e17a6f18...17bf9`). "New" is the file that was just written, "old" the one
of the version before. For the data folder one library was held, for the setup `node.exe` or `python312.dll`. The reader let others read and delete, as
DiagTrack does; "writing allowed" is a reader that lets others write as well, "nothing allowed" one that shares nothing.

| What a person does | Held | c3f3931 | 9223802 |
|---|---|---|---|
| first start | new, 1 s | works | works |
| first start | new, 4 s; 25 s with writing allowed | **`PROGRAM_NOT_USABLE` without a reason** | works |
| repair of the copy in the data folder | old, 1 s and 4 s | works | works |
| repair of the copy in the data folder | old, 25 s, writing allowed | `RUNTIME_DAMAGED` | works |
| repair of the copy in the data folder | new, 1 s | works | works |
| repair of the copy in the data folder | new, 4 s; 25 s with writing allowed | **no copy left, "PADOS has not been initialized"** | works |
| repair and update with the setup | old, 4 s | works | works |
| repair and update with the setup | old, 25 s | refused, "in use" | works |
| repair and update with the setup | old, 25 s, writing allowed | refused, "in use" | not tried |
| repair and update with the setup | new, 4 s | **refused, "not written correctly, compare the SHA-256"** | works |
| repair and update with the setup | new, 25 s | not measured (see below) | works, also with `python312.dll` |
| repair and update with the setup | new, 25 s, writing allowed | refused, "in use" | works |
| ordinary start | program file, 4 s, nothing allowed | **"damaged, run the setup again"** | works |
| ordinary start | program file, 40 s, nothing allowed | **"damaged, run the setup again"** | `FILE_IN_USE` after 19 s: "try again in a minute" |
| uninstall | 4 s, deleting not allowed | works | works |
| uninstall | 25 s, deleting not allowed | code 2, names what is in the way | the same |
| uninstall | 25 s, deleting allowed | works | not tried |

After every refusal of the setup the version before was whole. In every failed or refused case the next try, with the file free again, worked,
and the project was there.

**A mistake of this test.** For "new, writing not allowed" the first test counted the seconds from the exchange of the folders on. The setup of
c3f3931 refused before that, so in these 8 of 39 cases the file was held until the setup gave up, not for 4 or 25 seconds. The case with 4 seconds was
measured again, counted from the start of the comparison; the one with 25 seconds was not, for a longer hold cannot help a setup that does not wait.

The setup now waits 30 seconds instead of 10 for a file in use, new or old. There was no reason for the shorter time: it shows its progress
meanwhile. A start tries for 10 seconds, but it looks twice before it calls anything wrong, so it takes about 20 (`launcher/check.c`,
`tests/release_supply_chain/test_windows_file_in_use.py`).

When files on both sides are in use, the setup can neither finish the exchange nor take it back; `setup.pending` stays and the next start puts the version
before back. The setup said nothing of this, and its log named `cli.old` and the others as leftovers that may be deleted, although they were
that version. Both are corrected (`test_an_exchange_that_can_neither_be_finished_nor_taken_back_is_not_called_unchanged`).

How long the exchange of the copy in the data folder can take: 30 seconds for each of three steps (aside, in, back), and 11 seconds on this computer
for copying and comparing, so about 101 seconds. `stop` can try it twice, about 202 of its 900 seconds. `status` has 300 seconds and never
touches the copy.

**What now catches it.** The test program asks at every refused change who has the file open, writes each refusal into the evidence
(`held_files`), and waits at most 30 seconds, only for a program that cannot be PADOS (`held_files.py` has the rules). At a failure the programs
of the installation and the holders of its files are written down before anything is removed (`at_the_failure`).

**What was wrong with that, found on 1eb9227.** The hosted Windows job failed because a program that was just ending no longer told its path.
The test forgot what it had said a moment before. It also wrote again after each question; when the holder let go between the refusal and the
next question, Windows named nobody, and that counted as a failure while PADOS ran. Now a program with the same number and start time stays
known, and the test asks until nobody has the file open before it writes again. A refusal that nobody explains while PADOS runs is a failure, as
before. What is new: a named holder of others explains the whole wait, until nobody has the file open. Refusals within one change count towards the limit of three, which is stricter. 30 tries each:

| Who has the file open | 1eb9227 | now |
|---|---|---|
| another program for 1.5 s; PADOS runs and does not touch the file | 19 failures, all wrong | 0 |
| the same, then PADOS for 1 s | 30 failures, PADOS named in 30 | the same |
| the same, then PADOS for 0.1 s | 30 failures, PADOS named in 11, "not named" in 19 as in the first row | 23 failures, PADOS named in all; beside other tests 29 |

**A limit of the test:** one question takes Windows about 0.15 seconds. PADOS holding the file for about 0.1 seconds during the hold of another
program was seen in 52 of 60 tries, not in all, and a shorter hold is seen less often. When it is not seen, the change is made and the run counts
as `WAITED`; 1eb9227 failed in all 30 such tries, but named PADOS in only 11. The evidence therefore names the programs of the installation
that ran at each refusal and at the end (`own_programs`). Nothing judges this list, and a program that starts and ends in between is not in it.

A test helper wrote over a copy of the uninstaller right after its end. Windows refused that in 2 of 25 tries for less than 0.1 seconds, holder
not named; the cause is open. Each run now uses a new name.

## What the review of 3209973 found

The complete acceptance of 3cdf5a3 has these changes and the three new steps.

| What was wrong | What it is now |
|---|---|
| No step showed the released `PADOS.exe` with an undamaged program: every start went through `pados-run.exe`. The reason in the list of files that are not tried said something else | The step "the entries of the Start menu start and stop an undamaged PADOS" opens the shortcut as a click does, with a stand-in for the browser, and runs the entry for the start of Windows and "stop" |
| "All kinds of damage at first start" said more than the evidence: for c00412e it was one case, a cut `python312.dll` | All 25 cases (five files, five kinds) run before the first start, too. At upgrade and uninstallation all five files are damaged at once, each in another way |
| No test showed that the **setup** refuses while an update, a backup or a restore is at work, only that "stop" does | It did refuse. A test for the setup and the uninstaller, and a step with the released program |
| Neither the kinds of letters in the folders, nor their lengths, nor the exact start stood in the evidence | `folders` and `began_at` in every evidence file |

## Limits that stay

- The portable version has no setup. In a folder that PostgreSQL cannot read, its first start stops with `POSTGRES_PATH_NOT_SUPPORTED`.

- If `PADOS.exe` or `pados-run.exe` itself is damaged, Windows shows its own message when a person starts it: no program can check itself
  before it runs. The setup and the uninstaller have a copy of their own and are not affected.
- The list finds damage. It is no protection against a program that runs under the same account and can rewrite the list.
- The programs are not signed.
- A copy that failed or was killed stays in `new-<build>` in the program folder. The same setup uses it again; it is not deleted by another
  setup or by the uninstaller. The same is true for `old-<number>`: the rest of an earlier version that could not be deleted.
- While an old and a new folder change their names, a power failure leaves a mixture. It is never started: the next start or setup first
  puts the version before back.
- A hard link that somebody puts into an unfinished copy of a setup is not looked for; the setup would write into the linked file. Only a
  program of the same account can make one.

## Proof

**692006f** (`692006fae8c6f90efcb634bb450dddb50c3f5bce`), from a clean checkout, built on the development computer:

| File | Size | SHA-256 |
|---|---|---|
| Setup | 81,075,019 bytes | `0f8c5a7bb70a8efdf0ec39edb3ac2d8a4894bedeb509dd62924fe5b91081e22e` |
| Portable ZIP | 125,762,092 bytes | `f87f6d61346654b8c585d2fc67388e1d661ab2d2bf97e682b0e8ecf599e77127` |
| SBOM | 50,582 bytes | `dd4124d621900d78b82c045173a1773362a276bcd78006bb883114e78088dd18` |

Three starts of it at the same moment on one folder answered 2, 2 and 0: one installed, two refused, nothing was left after the uninstallation
(evidence `53adf6460672354a335667cbc310b95ff6939ea13c240aee4f54a594e6ad0592`). The Windows log has no event "Application Popup" 26 since the
build began. The five local runs took this one setup, and no run was repeated. While the complete run of 781019d was at work the Start menu
program of Windows was restarted with the owner's consent, to free memory; that was before 692006f was built.

**6f418f1**, from a clean checkout, built on the development computer; handed to the owner for trying on 2026-12-26:

| File | Size | SHA-256 |
|---|---|---|
| Setup | 81,009,555 bytes | `3cb90f402647aad0283947a1e359e30521b653946e3f38e88f2b314e8adbd543` |
| Portable ZIP | 125,649,250 bytes | `ae057b7566dbdb316484e54a8f754ecf5f0a3dbc1597128ab8923cba6a003400` |
| SBOM | 50,582 bytes | `2e3b06e81bd2473c1b760613932cf834b3f161c74b9c9ce1ce3d1c2bf0f78b81` |

Three starts of it at the same moment on one folder answered 2, 0 and 2.

**3cdf5a3**, from a clean checkout (`"dirty": false` in the build report and in every evidence file), built on the development computer:

| File | Size | SHA-256 |
|---|---|---|
| Setup | 80,920,472 bytes | `f8a9b7c4e87dabe3560a2c758639608be8bbe80202db6ad7b2a5db22420a0825` |
| Portable ZIP | 125,506,364 bytes | `15fea3a42dc699e5b3a25210cbfb7a8ae6c9eace9e7d2bb7637ac365b06ee1f3` |
| SBOM | 50,582 bytes | `4da27fb15a5468628a404013f3e61d3ec66298f91db3e00d91d1ef53c7358f04` |

Three starts of this setup at the same moment on one folder answered 2, 0 and 2: one installed, two refused. The program started, nothing was
left beside it, the uninstaller answered 0, and the entry was gone. The Windows log has no event "Application Popup" 26 from the start of the
build (2026-12-25T22:03:56Z) to the end of the last run; the same question finds an older event, so it does ask. Builds of the same commit are
not equal byte for byte (register: SETUP-BUILD-PATH).

**c00412e.** Both builds were made from a clean checkout (`"dirty": false` in the build report and in every evidence file).

| File | Built on | Size | SHA-256 |
|---|---|---|---|
| Setup | development computer | 80,893,280 bytes | `f10aeab0157a85eaa75628c921e5a313958bd9cb537b596fb6ab6a676efd32c7` |
| Portable ZIP | development computer | 125,442,989 bytes | `7f33db4a03460ea14ccfc8e1667992f91bd122eebc2e577b5813d8e2c8fd0311` |
| SBOM | development computer | 50,582 bytes | `e5a5fd51d3075a6a4c876359c19e7539ba439ddc80c64e41f5c1a15db0017471` |
| Setup | hosted Windows | 80,887,786 bytes | `c77a994218305a57e2b5703bcf7d219c7602baaf02d28f7da71db02544c60291` |
| Portable ZIP | hosted Windows | 125,440,927 bytes | `7ea8a4eae87321cde9cb59f0825c2027048657f6f67a2bcb45dc69e509bfc748` |

The two builds of the same commit are not equal byte for byte. Each has its own evidence; a hash of one says nothing about the other.

**Several setups at once on one folder** (the setup file of the table above): three starts at the same moment gave the answers 2, 0 and 2: one installed, two refused. The installed program started, nothing half-made was left, and its entry was gone after the uninstallation. The uninstaller answered 3 there instead of 0: see [defect 5](#defect-5-never-started-was-taken-for-moved).

**Error windows.** The Windows log of the development computer has no event "Application Popup" 26 from the start of the build (2026-12-25T01:32:26Z) to the end of the last run. That includes the steps that damage files on purpose. The hosted evidence lists none.

## The twelve points of the order

These are the points as the owner wrote them, in short. "Local" is the development computer, "hosted" is run 51702252642; both are
commit c00412e. The runs of 3cdf5a3 repeated all steps and added the two that were missing (all kinds of damage before the first start, and the
entries of the Start menu with an undamaged PADOS).

| # | Point | State | Proof |
|---|---|---|---|
| 1 | Keep the scene, the package, the runtime files, SHA-256, processes and logs | done | Kept outside this repository: the setup and the packages of the failure with their hashes, the cut `python312.dll`, the process tree, the events of Windows, the logs and evidence of every run |
| 2 | Machine type of `python.exe`, `pythonw.exe`, `python312.dll` and every native file | done | All x64: 114 native files in the package of the failure, 118 in the next builds. `test_native_files.py` and the build refuse another type |
| 3 | Whole files, sizes, official origin, SHA-256 before and after packing | done | [The file was damaged on purpose](#the-file-was-damaged-on-purpose); `digest_chain` in the build report; step "the installed files are those of the build": 8,819 files, equal |
| 4 | Visual C++ runtime, UCRT, search path for DLLs, dependencies of native modules, recursively | done | Found defect 6: `msvcp140.dll` was missing. Now every import is in the package or on a list of parts of Windows. Step "every native file loads, and only from PADOS and Windows", local and hosted. `pdfium.dll` was not in that step for c00412e: it was checked apart, with the Python of the released ZIP and only System32 in PATH, where it rendered a page. Since then the step covers every native file, and fails for one that nobody covers |
| 5 | Races between parallel runs: shared runtime, overwriting, clean-up, unfinished unpacking | done | Not the cause of the window: one run used that folder, step after step. The search found two other races, [defect 3](#defect-3-setups-at-the-same-moment) and [defect 4](#defect-4-two-pados-that-start-at-the-same-moment); both are changed and have steps of their own |
| 6 | Paths: Chinese, blanks, long, plain English | done | The five local runs above, and Thai with Korean; `test_windows_names.py`. A data folder may have 97 characters; a longer one is refused before anything is copied |
| 7 | Repair the cause in packaging, not only on one computer | done | [Fix](#fix), points 1 to 5; both causes are in the product ([Cause of defect 2](#cause-of-defect-2)) |
| 8 | A check of machine type, wholeness and dependencies before Python starts | done | Local and hosted: step "every kind of damage through every door", 25 cases (five files, five kinds), each through three doors, with an installation that was in use. Before the first start: one case, a cut `python312.dll`; the 25 cases there came after c00412e. At upgrade and uninstallation: all five files damaged at once, each in another way. In the data folder: five files, one after the other, each in another way. `PADOS.exe` and `pados-run.exe` cannot check themselves ([limits](#limits-that-stay)) |
| 9 | Detect error windows, limits for processes, keep exit codes | done | `test_error_window_guard.py`; step "a start that is ended at its limit"; exit codes in the evidence; no event 26 in the log of Windows |
| 10 | Accept a rebuilt package on a clean system, without the Python or PATH of the development computer | done, with a limit | Only System32 in PATH, no variable of Python or Node.js, every library from PADOS or Windows, on both computers. **Both do have developer tools**, and the development computer has a `msvcp140.dll` in System32; the hosted one is a new Windows Server for each run, not a Windows 11 of a person. A sound driver (local) and the virus scanner (both) push libraries in; the evidence names them |
| 11 | Install, start, use, stop, uninstall, install again, and parallel runs apart from each other | done | All 26 steps in each run; [three complete runs at once](#the-complete-acceptance-runs) |
| 12 | Regression tests, release checklist, analysis of the cause, evidence in PR #42 | done here; the comment in the pull request links this document | `tests/release_supply_chain`, `docs/releases/WINDOWS_INSTALLER_RELEASE_CHECKLIST.md`, this document |

## Not covered

- The files are not signed. What SmartScreen says to a person who downloads them was not tried.
- No run on a clean Windows 11 Home or Pro without developer tools. The hosted computer is a Windows Server with many tools; Windows
  Sandbox was not switched on here, so it was not used.
- On the development computer the whole folder `tests/release_supply_chain`, with all tests of the setup, ran in one go after c00412e, with the
  changes of defect 5: 711 passed, 7 skipped, none of them a test of the setup (4 need Linux, 3 the right to make symbolic links).
- What needs an elevated process was tested on the hosted Windows only.
- No person without knowledge of PADOS has installed it by hand yet.
