# CHANGELOG

## Unreleased (candidate of 0.1.0-alpha.2)

Short version for users: `docs/releases/RELEASE_NOTES_0.1.0-alpha.2.md`.

### Turning on AI

- **Added:** `pados ai setup`, on Windows also **Set up AI** in the Start menu: choose a model and projects by number. PADOS measures and
  registers the model, allows it after your typed `yes`, sets the model for work and offers the restart. A cloud model is optional.
- **Fixed:** the installed command line did not have `abilities`, `connectivity`, `goal`, `research` and `schedule`.
- **Fixed:** `pados model measure` did not find the models when Ollama kept them in another folder than its default.
- **Fixed:** paired pages asked for a control token in a field that they do not show.
- **Fixed:** a question that was sent to a cloud model stayed in the text box.
- **Fixed:** bold text in answers and drafts was shown as `**`, and a sum of zero as `USD 0E-10`.
- **Fixed:** the quote report cut a long quote inside a word and without a mark. It now ends with whole words and shows where it was cut.

### What may go to a cloud model, checked at every attempt

- **Fixed:** an answer that rested on a document only through an earlier answer did not record it. After a retry, content of a document
  above the permitted level could reach a cloud model by way of the history. Every answer now records all documents behind it.
- **Changed:** in a conversation from before this version, earlier answers whose documents are not known stay on this computer. The page says so.
  In a new conversation you can repeat what the cloud model needs to know.
- **Fixed:** a connection that was switched off, or a price that rose, while a question waited or was about to be repeated did not stop it. Both are
  read again before every attempt, and **Stop** ends the pause before a repeat.
- **Fixed:** when an attempt was refused after another one may have arrived, the reserved amount of both was given back.
- **Fixed:** **Add a cloud API** accepted addresses inside a private network. Such an address is refused, also when a name leads to one later
  (`GATEWAY_ADDRESS_NOT_PUBLIC`). Connections made before keep working without this check; add them again to get it.
  The card of such a connection says so. In a network with IPv6 only, public servers behind NAT64 are reachable again.
- **Fixed:** a gateway that reported negative token counts lowered the money spent, down to a record that blocked every gateway. An unreadable
  answer or a full disk gave the reserved amount back although the text had left. Now it stays counted, and a damaged sum is counted again.
- **Fixed:** an answer of a gateway was read to its end before its size was checked. Reading now stops at the limit.
- **Fixed:** a waiting question was sent with the old limits after a person had lowered them (`MODEL_LIMITS_CHANGED`), and a waiting picture with
  the old level of its project or for another model than the present one.
- **Fixed:** free text from the headers of a gateway could reach receipts. Only numbers, times and known words are kept, also for the reason why an answer ended.
- **Fixed:** the search before old document versions are removed followed links out of the stored results. It now stops and removes nothing,
  also when the folder of the results is a link itself.
- **Fixed:** the copy of a file stayed on the disk when PADOS ended before its import was recorded. It is deleted at the next look or import,
  but not when the folder of the uploads is a link.
- **Fixed:** imports of two projects that ended at the same moment could together pass the limit for waiting files.

### Decisions, recovery and signing out

- **Fixed:** the same approval with a reason, sent again after a lost answer, was refused instead of answered with the stored decision.
- **Fixed:** withdrawing an approval was answered as done already when only the beginning of the request key was the same.
- **Fixed:** **Decisions** and **Today** did not say when a waiting or running entry was left out of a long list.
- **Fixed:** an approved request that nobody started was missing under recovery when it had waited more than 14 days for its approval.
- **Fixed:** two sign-outs at the same moment were recorded as two, and the second one moved the time of the first.

### Where a local model runs, and its memory

- **Fixed:** Exclusive Inference Mode could run a model on the processor while its check promised the graphics card, and said nothing. It now asks
  the server program for its devices before the start, reads after the load where the model is, and shows "graphics card", "partly" or
  "processor only" with the reason and what to do. A model that needs the card and does not get it is refused (`MODEL_NEEDS_THE_CARD`).
- **Fixed:** the `llama-server` that comes with Ollama found no graphics card when PADOS started it. PADOS now shows it the CUDA files in its own folder,
  and lets the driver find its cache; without it each start on the card took a minute longer and first questions failed.
- **Fixed:** a measurement took the memory of the whole graphics card as the memory of the model. The same model got 5455, 6361 and 4294 MiB, and could
  be refused although it fits. A measurement now loads and unloads the model and books only the difference, says when other programs
  moved it, and stores nothing when it cannot be told apart. A model on the processor gets a measurement that says so.
- **Measure again:** every measurement made before this version can contain the memory of other programs, or call a model on the processor a model on the
  card. It stays valid. The Models page and `pados model list` mark it and give the command.
- **Changed:** a llama.cpp or vLLM server on Windows that PADOS did not start in Exclusive Inference Mode can no longer be measured, because nothing says
  how much memory its model has (`GPU_MEMORY_NOT_ATTRIBUTABLE`).
- **Changed:** a measurement takes a short first look and ends at once, not after minutes, when another program uses the model
  (`MODEL_USED_DURING_MEASUREMENT`) or the memory of the card moves too much.
- **Changed:** `pados exclusive plan` starts nothing. `--ask-server` starts the configured server program for a moment and asks for its devices.
- **Fixed:** the model suggestion could say "not loaded" for up to 15 seconds after a model was loaded.

- **Fixed:** measuring a model that the runtime cannot load, for example because the memory is too small, ended with a program error at the terminal and
  with "does not answer" on the page. It now says that the model could not be loaded, and what to do.
- **Fixed:** the check whether a model sees pictures could fail a model that sees well: the zero had a stroke inside, and `qwen3-vl:2b-instruct` read
  it as a nine in 20 of 100 pictures. If a model failed this check before, press **Check whether it sees pictures** again.
- **Fixed:** an installation showed "This folder was not measured" for its logs. The page and `pados storage report` now look in the folder that PADOS
  writes to and cleans up. `--runtime-root` still names another folder.
- **Fixed:** a plan that has no step because no model is ready said only that there is no open task to run. It now gives the real reason and the next step.
- **Fixed:** the suggestion of a model said "measured for this kind of work" and below it that nothing is known about it.

### Pages without text

- **New:** the import of a PDF or a scan names the pages on which no text was found, for example "No text found on 2 pages: 3, 7". The details of
  the document and an opened quotation show it too. Before, a scan lost such pages without a word, and a PDF told only how many.
- When no page of a scan has text, the import says that and adds nothing. Where a page names a font that is neither in the file nor on the computer,
  that is given as the likely reason.

### A run that moves on while you click

- **Fixed:** when a run ended in the moment in which you pressed Cancel on its page, the page showed only that the action was refused, kept the old
  state and stopped looking for news. It now shows the present state and says that nothing was changed.
- **Fixed:** after the first authorization of a model, the page Models told you to authorize it again. It now says that PADOS must be started again
  once. The state of a text recognition engine or malware scanner that is set up is no longer shown in red.

### Protection of files on Linux

- **New:** on Linux, programs that read a document (every format, the page renderer and Tesseract) have no network, cannot open or change
  your files and start no other program. Before, they had limits only. This uses Landlock and seccomp of the kernel, without root and without a new
  dependency.
- **Changed:** a Linux whose kernel lacks one of the two reads no documents any more: older than 5.13, for example Debian 11, Ubuntu 20.04 and RHEL 8, or
  with Landlock switched off. The import says `KNOWLEDGE_LINUX_BOUNDARY_MISSING`, and `pados doctor` and `/health/ready` name the missing part.
- **Fixed:** on Linux, an MCP server and what it had started went on running when PADOS was killed during a call. They end with it now, as
  on Windows.
- **Removed:** `scripts/backup.ps1` in docker mode. It wrote one unencrypted dump of one database. It now refuses and names
  `pados backup --encrypt` and what that needs; `scripts/smoke_test.ps1` refuses docker mode too. `scripts/restore.ps1` still reads such dumps.

### Control token

- **Fixed:** when PADOS was ended in the middle of `pados secret rotate control-token` (a crash, a power failure), the new token did not fit the
  configuration, and PADOS refused its own launcher for good. The next start notices this and makes a new token. A token that you keep
  elsewhere yourself, without one in PADOS, is not touched.

### The npm package on Windows

- **Fixed:** `pados init` ended without a message when the data folder or the package lay below a name with letters outside ASCII, such as a
  Windows account with a Chinese name. Node.js itself ended there (22.17 and later; 24.0 to 24.14); 24.0 to 24.13 also at `pados up`, `down` and `uninstall`.
  PADOS now copies and removes its program files with simpler calls. The setup program was not affected: it brings Node.js 24.24.
- A copy of the program that was interrupted is removed by the next `pados init` or `update`. It was never used, but it stayed.

### Architecture pictures

- `docs/architecture/public/views/README.md`: eleven views of what the code does, each with the files behind every box. They
  replace the picture of 2026-12-23, which stays as a dated record. A test fails when a named file no longer exists.

### Language servers

- New kind of work **Find where a name is defined and used**: name a file, a line and a name in it.
- New kind of work **List the problems a language server reports**, for the project or for some folders or files.
- `pados language-server allow | list | remove`: the owner allows an installed Pyright, basedpyright or TypeScript 7. PADOS copies it, tests the copy in the
  sandbox and binds each approval to its version and SHA-256. PADOS brings no language server and installs none.
- The server runs only in the sandbox, on a copy of the source files, without a network and without settings of the project. Results name what was not
  looked at; an answer that is not finished is never shown as "nothing found".
- New setting `PADOS_LANGUAGE_SERVERS`. See `docs/packs/language_servers/LANGUAGE_SERVERS.md`.
- **Fixed:** a file or folder without rights that a project check left behind no longer stops every later check of the project, also when it was closed
  with an access list of Windows. What cannot be removed at all stays without stopping new work, up to 8 folders.
- **Fixed:** an installed PADOS refused `pados provider-key` as an unknown command, although the guides name it.
- **Fixed:** deleting the data at an uninstallation also removes the drafts, the working copies and the copy of Python of the development
  factory (`factory-drafts`, `factory-work`, `factory-toolchains`), and the copies of language servers. The first three stayed before.

### Windows setup program (0.1.0-alpha.2)

- **Fixed:** a setup that met its own unfinished copy (`new-…`) while another program used a file of it refused with "is the disk full". It now copies into a
  fresh folder and names the old one. A setup that cannot write `uninstall.exe` because a program uses it waits 30 seconds, not 10, and says that.
- **Fixed:** `delete-data` and the uninstaller began to delete although another program used a file, and ended in the middle, the first with the name
  of a Python error. Both now look first, wait up to 30 seconds, and then say `FILE_IN_USE` with nothing deleted; the uninstaller looks at the program before
  it deletes the data. A file that is taken after that look gives `DATA_PARTLY_DELETED`; a second try deletes the rest.
- **Fixed:** on a full disk the setup ended in the middle without a reason in its log. It now compares the free space with what it needs before it changes
  anything, and names both.
- **New:** a setup program and a portable ZIP for Windows. They need no administrator rights, Node.js, Python or PostgreSQL. PADOS
  brings a private PostgreSQL 18 with pgvector that only this computer can reach. The first start sets everything up and pairs the
  browser without a code to copy. Not signed: check the SHA-256. Guide: `docs/install/WINDOWS_INSTALLER.md` (also in Chinese).
- **Changed:** `pados update` makes and checks a backup before a migration, starts the new version once, and goes back by itself if
  something fails. It compares the content of the two versions, so another build with the same version number is no longer called up
  to date. An older package is refused. `--rollback --with-backup` also takes the databases back.
- `pados restore --from BACKUP --activate` uses the restored copy at once; `--switch-back` returns to what was used before.
- The password of the private database and the control token are in the Windows Credential Manager, not in a file:
  `pados secret rotate database | control-token`. Existing installations are unchanged. The uninstaller deletes them, and the keys saved with
  `pados provider-key`, together with the data, and keeps them when the data is kept. Deleting the data also removes the records of the development factory, of
  the checks of projects and of exclusive inference. Files that PADOS did not make, and models, stay and are named; the uninstaller then returns 3.
- The Start menu entry opens PADOS at `http://localhost:<port>`, where a security key can be used, when no other program holds that name.
- A PostgreSQL server without pgvector is reported as `PGVECTOR_MISSING` with instructions.
- A version that was given out cannot be built again (`packages/released-versions.json`).
- **Interrupted updates.** An update that is killed or loses power is taken back at the next start, from the backup it made. Commands that
  start, stop, update or restore wait for each other or refuse with `PADOS_BUSY`. A missing database is reported and never replaced by an
  empty one. Deleting the data removes only what PADOS made, in a folder that
  PADOS made, and not data that another installation uses. `pados restore --switch-back --original` returns to the data before the first
  restore.
- **Scanned PDF files are read by the installed program.** PDFium, which turns their pages into pictures, was missing from the packages. It is
  in them now, with its licenses. Tesseract stays a program that you install yourself, with the languages that you want. When the data
  of a language is missing, the import says so; before, Tesseract went on without it and Chinese became meaningless Latin letters.
- **Search by meaning passes over what the model can not read.** Many memories that it refuses no longer keep the older ones from being
  read. A text that was only too slow, or needed too much memory, is tried again after an hour; before, it was left out for ever.
- **Contained document readers.** The limit of written data also counts the hidden streams of files and folders, and a program copy with
  a file that does not belong there is made again. When Windows does not let contained programs into the background desktop, the
  message says so and what to do.
- **A running import can be cancelled.** No document is added then. A scanned PDF shows the page that is being read and has 30 minutes for all its
  pages (`PADOS_KNOWLEDGE_OCR_MAX_SECONDS`). When the disk gets full during the reading, the import says that, and no longer
  that the file is too large.
- **Damaged program files.** `PADOS.exe` and `pados-run.exe` compare every program file with a list before Python or Node.js starts. A
  missing or changed file is named in a PADOS message (or gives exit code 40 without a window); Windows' own error window no longer
  appears and nothing waits for a click. Before this, a damaged file could stop the setup and the uninstaller behind such a window.
- **PADOS that ran as administrator.** Private folders (the database, backups, staging, ledgers) now give the account itself a right.
  Python made them for the administrators only when PADOS ran as administrator, so the private database could not be made in such a folder,
  and a later normal start could not open them. Folders of an earlier run are named with `FOLDER_OF_ADMINISTRATORS`,
  and one start of PADOS as administrator (Start menu or `pados up`) repairs them. A failure of the private PostgreSQL now says what
  PostgreSQL said.
- **A stop that is refused changes nothing.** The setup, the uninstaller, "Stop PADOS" and `pados down` refused while a backup, a restore or a
  migration worked on the data, but PADOS was already stopped by then. Now they look first, and PADOS goes on running.
- **Fixed:** a start that was just ready when its time limit ended (`pados-run.exe --limit`) said that PADOS runs, and behind it that it had
  timed out, with exit code 42. Now one command gives one answer: a start that is ready counts as started, else all of it is ended.
- **New:** the portable ZIP can carry its data: make a folder `PADOS-Data` beside `PADOS.exe` before the first start. When the folder was
  copied, or its drive letter changed, PADOS notes the new place in its settings and databases, closes the data to other accounts and says that
  keys stayed behind. A network folder, a disk without access rights and data of another account are refused. Without that folder nothing changes.
  At each new place a window asks whether the data is yours, before anything in it is touched; use only your own, for data is as trusted as a program.
  After the yes PADOS goes on with projects, documents, database, backups, models and plain settings, puts everything else aside into
  `before-<time>`, and names what has to be entered again. Links in projects are put aside, not followed. PADOS does not
  check the database, so a yes to the folder of somebody else can cost the Windows account.
- The setup copies a new version into a folder of its own, checks each file and only then replaces the program. A second setup on the same
  folder is refused, and so are folders with too long a path, before anything is copied.
- Two setups that were opened at the same moment could both stop with "files are in use" and leave an entry without a program. One of them
  installs now. A setup whose own helper program cannot start says so, with its name, before it writes anything.
- Two PADOS that start at the same moment, for example those of two accounts, could both find port 8088 free; the second one then failed
  with `START_FAILED`. It now takes another port, and so does the private PostgreSQL. `pados up` reports this case as `PORT_IN_USE`.
- When another program takes the port during the first start of an update, the update is kept and that start is skipped. Before, a good
  version was taken back and not offered again.
- When the setup program's PADOS takes another port, the start page says so once and `pados status` names both ports: the old address
  can lead to another program. Only the two web addresses of the old port are changed in the settings, not others that you added. A port from the
  environment variable `PADOS_API_PORT` is not changed; the start says `PORT_IN_USE`.
- A private PostgreSQL that repairs its data for long after a crash is not taken for another program on its port.
- A damaged PADOS that is still running can be stopped from the Start menu and the terminal, and the setup and the uninstaller stop it by
  themselves, but not while an update, a backup or a restore is at work. The database is shut down in order. A setup that was killed while
  it replaced the program is undone at the next start, also when a part of it still works on.
- The setup refuses a folder whose name the database cannot read on this Windows, before it changes anything.
- A backup without encryption, and so the backup inside `pados update`, also works in a folder whose name has letters outside the code page
  of Windows. `pg_dump` could not open its file there.
- The uninstaller of a second installation that shares its data with another one stops PADOS first, instead of refusing, and says so.
- After an interrupted setup whose exchange cannot be taken back, `check` names the damage and `stop` works, instead of "a setup is at work".
- `pados key reset` also revokes keys that were written into `remote.json`, and says so when that file cannot be read.
  A damaged `remote.json` of any shape no longer stops the command.
- `install.txt` that was cut short no longer makes PADOS start with another data folder. Every refusal of the setup is in its log.
- The uninstaller says when a part of the program could not be deleted (exit code 2) and can be repeated. This is now also true for its
  single files (`install.txt`, `uninstall.exe`, the start log) and the entry for the start of Windows, which could stay without a word.
- The uninstaller no longer says that the data is not affected, or was kept, after it deleted the data. It also says when only a part of the
  data could be deleted, or when the data folder cannot be reached. It removes the entry for the start of Windows last, and only when this entry starts this program.
- A PADOS that was installed and never started is removed without a sentence about data and keys that may still be there, and with exit code 0.
- The command line checks the copy of the program in the data folder before each command and makes a damaged one again.
- **Fixed:** while a virus scanner or another program read the new copy of the program for about three seconds or longer, the very first start ended
  with `PROGRAM_NOT_USABLE`, and a repair left no copy in its place and said that PADOS "has not been initialized". A second try worked, and
  no data was touched. PADOS now waits up to 30 seconds, puts the earlier copy back when the new one cannot come, and says `RUNTIME_IN_USE`. A copy that is
  missing, because PADOS was ended in that moment, is made again. `pados doctor` names earlier copies that you may delete by hand.
- **Fixed:** the setup program refused at once when another program read one of its new files, and told people to check the disk and the
  SHA-256; an ordinary start called such a file damaged. Nothing was changed, and a second try worked. A start now waits about 20
  seconds and the setup up to 30, also for a file of the version before, and then they say that the file is in use (`FILE_IN_USE`).
- **Fixed:** when the setup could neither finish the change of the program folder nor take it back, because files on both sides were in use,
  its log named `cli.old` and similar folders as leftovers that may be deleted. At that moment they are the version before, which the next start puts back.
  They are not named any more, and the setup says that the change is not finished.
- **Fixed:** when another program took a program file while the uninstaller deleted the data, the log said "the program is removed now" and then that
  nothing of the program was removed. Only the second is said now. When all data was deleted and only the program could not go, that is said, too.
- **Fixed:** the setup deleted an entry in the folder "Startup" or in the Start menu that has the name of a PADOS entry but starts another
  program. It stays now, and the setup names it when PADOS has no entry of its own because of it. The uninstaller leaves it, too.
- **Fixed:** when `config` in the data folder is a link to another folder, "delete the data" also deleted the file `pados.env` behind it. Only the link goes now.
- **Fixed:** a damaged list of program files with a name that is no text was reported with broken characters; the list itself is named now.
- **Fixed:** the setup wrote over the file `uninstall.exe` of another program when it was alone in the chosen folder. It refuses such a folder
  now, and one with an `install.txt` of another program. What is left of an earlier PADOS can still be repaired.
- **Fixed:** an entry in the Start menu or in "Startup" that leads to a missing `uninstall.exe` was taken for an old one of PADOS and deleted.
  It must lead to the place where Windows says that PADOS was.
- **Fixed:** an upgrade switched the start with Windows off when another program held that entry for the moment in which the setup began.
- **Fixed:** the setup called a disk full that has more free space than 2,000,000,000 MB, as a network share can report.
- The Windows package now has `msvcp140.dll`, which one Python module and the optional search engine need. The build refuses a package that
  needs a DLL that not every Windows 10 and 11 has. Report: `docs/audits/P0_WINDOWS_RUNTIME_IMAGE_2026-12-24.md`.
- Backups also hold the settings of MCP servers, MCP clients and skills. Tokens are not in them, only their digests.
- The private database password is never given to another program that took the port of the database.

### Small gaps closed

- **Fixed:** a junction, a link between folders that every Windows account can make, is no longer followed out of a folder. Before the engine of the
  search by meaning is loaded, PADOS deletes its `__pycache__` folders, and it would have deleted those behind a junction, too. The repository index and
  the check of Markdown links read files behind one, the copy of the program that confined workers read took them in, and so did a release bundle. The
  development factory, a reviewed batch of documents and the check of the runtime refuse a junction.
- **Changed:** the repository index leaves out files that are symbolic links.
- **Changed:** a computer whose last check is too old is shown as **Not known** on the overview and in the Remote console, no longer as
  online with an extra tag. Its load is left out and its models count as not verified. Work was never sent on the word of an old check.
- `pados machine allow NAME` and `pados machine disallow NAME`: the permission to sign in to a registered computer, without writing
  `machine_credential_policy.json` by hand. It shows the address, host key, account and credential reference, asks for typed words at
  a terminal, and ends when one of them changes. `machine add`, `machine test` and `machine remove` now say what to do next.
- `pados factory issue NUMBER`: a plan draft of the development factory from one GitHub issue of the project. The issue's text is quoted
  as somebody else's, cut to a size and cleaned of invisible characters; the task's placeholder must be replaced, and a
  person approves the plan as before. The approval, each decision, the pull request's confirmation and the run say that the plan came from an issue.
  Tested with a stand-in for `gh`, not against GitHub (NOT_LIVE_VALIDATED).
- `pados factory pr`: when `git` ends or reaches its time limit, everything that it started (a credential helper, a transport) ends, too. Before,
  such a program could hold the command until it ended by itself, or go on alone.
- The security documents say what is true now: https to other computers is required, and pinned for devices
  added with a join code (`pados node list` names the others), an old check is not shown as online, and
  Windows Hello is a key that accepts results but not a way to sign in.

### Work on another device while the database is away

- **Fixed:** when the database of PADOS did not answer for a moment while a device worked, the step failed with a code that says nothing (`e3q8`), and
  the job went on alone on the device. PADOS now asks again, as long as it waits for a lost device. Until the permission can be read,
  nothing is sent and no answer is taken. When the database stays away, the step fails with
  `DATABASE_UNAVAILABLE` and the job is ended on the device, later if the device can not be reached at that moment.

### Drawings (DXF)

- **Import a DXF drawing** into a project. Its texts, attributes, overridden dimensions and the names of its layers and blocks are found by the
  search and can be quoted with layer and handle.
- New kind of work **Report what a DXF drawing says**: version, unit, layers, objects, blocks with quantities, title block, texts, dimensions with the measured
  value beside the overridden text, extents, CSV files and a simple preview. What was not read is listed. A unit that is not stated is not guessed. No AI.
  Quantities are what the drawing shows: objects that are switched off are left out and listed, and what stands on layers that are off or frozen is a number of its own.
  A block that a leader shows, such as a balloon, is in no quantity and has a column of its own.
- New kind of work **Compare two versions of a DXF drawing**: what was added, removed and changed in the file, layers, texts, dimensions, blocks,
  parts with their attributes, and types of objects. Each section names its fields, and a list names what is not compared, such as shapes and positions.
  Two values that changed places are two changes. Where the handles can not show it, the comparison says that it can not tell, never "no difference".
- DWG and STEP are refused with a message that says what to do.
- **Changed:** a form that asks for documents lets you choose an older version of a chosen document.
- Not tested with files of a real CAD program. See `docs/packs/drawings/DRAWINGS_CAPABILITY_PACK_V1.md`.

### Memories by meaning, and models from the page

- **Memories are found by meaning in every place**, if the optional local model is installed: in the general search and among the
  memories given to a piece of work, joined with the word search. The pages say which way was used. New and changed memories are
  read without a button. Which memories may be used in a project, and at which level, is unchanged. The command `pados loop step`
  still chooses by words.
- **Install the model for search by meaning on the Knowledge page:** it shows files, sources, licences, hashes and free space, and
  can be cancelled and continued. Control token only, like model downloads.
- **Measure and register a local model, and take an authorization away, on the Models page.** One measurement at a time, only on a
  free GPU, with progress and cancel. Authorizing stays a command of a person at a terminal; the page says why. If exactly this
  model was authorized before, the page says for how many projects and asks before it registers.
- `pados model reset-work-list` sets a damaged list of running model work aside, once PADOS is stopped. Until then the refusal names
  the file and this command.
- Registering a model that was authorized before is refused when that authorization changed after the page asked, also when it is
  for as many projects as before.
- One memory that the local model cannot read no longer keeps the older ones of its project from being found by meaning.
- **Changed:** `pados exclusive run` is refused with `MEASUREMENT_HOLDS_GPU` while a model is being measured. The measurement goes on.
- **Fixed (Linux and macOS):** a program that Exclusive Inference Mode had paused could stay paused, although the receipt said `RESUMED`, when
  the session ended at once: the pause had not taken effect yet when PADOS looked. It is now always told to go on.
- **Fixed (Linux):** PADOS knew a program again by its creation time, which Linux works out anew whenever the computer's clock is corrected. The
  same program was then taken for one that had ended: a paused program stayed paused, a model server was not stopped, a place in the
  queue for the GPU was given away. PADOS now uses a number that does not change. End an exclusive session and stop the model servers that
  PADOS started before you update on Linux: the new version does not know the programs of the old one again.
- **Changed:** `pados model register` refuses a report whose catalog description does not follow from its measurement.
- The capacity list and the coding programs show words instead of the server's codes and English reasons.
- **Changed:** at most 8 requests to resume a run may wait at the same time; the next one is refused with
  `LOOP_CONTROL_IN_PROGRESS`.

### Documents and the search model in processes of their own

- **Windows: documents are read without a network and without access to your files.** The readers of all formats, the page
  renderer and Tesseract run in an AppContainer. Without it nothing is read, and the import says so. The first import after an
  installation takes some seconds longer, because PADOS copies its program files to `cache/contained`. A damaged copy is made again.
  The readers, and the checks of the development factory, see neither your screen nor your windows or clipboard. They can still read the
  environment variables of your account and settings of programs in the registry: keep no access key there.
- **The model of search by meaning runs in a process of its own.** A crash, a hang or too much memory no longer touches the server;
  search then uses words and the page says why. A text that ends it again and again is left out, and the import says so. The process ends after five minutes without a search and gives back about 1 GB.
  The vectors are the same, so nothing has to be indexed again.
- **Linux: nothing goes on without PADOS.** A check in the sandbox, a document reader or Tesseract used to run on when PADOS was
  killed from outside. Now it ends with PADOS, and systemd ends a check soon after its time limit in any case.
- Tesseract reads JPEG pictures on Windows. Before, each of them was refused with `OCR_FAILED`.
- Tesseract works on Windows when PADOS or its languages lie in a folder with a Chinese name.

### Checks of a project, Python outline, long plans

- New kind of work **Run this project's own checks**: a request names a command that the owner registered at the terminal with
  `pados project check add` (exact arguments, no shell). It runs only in the sandbox of the development factory, on a copy of
  the files of the last commit, without a network. The approval shows the exact command and the commit; when either changed
  afterwards, the step is refused. Without a working sandbox nothing runs and the reason is shown.
- **Keys of cloud models in the key store of the operating system** (Windows Credential Manager, or the Secret Service of a Linux desktop): `pados provider-key set NAME --for ADDRESS`, `rotate`, `list`, `delete`.
  A saved key goes only to the address it was saved for; the secret of a sign-in service (`--issuer`) only to that whole issuer. The key is typed
  at the terminal, is not shown, and is in no file, page, log, backup or export. A provider still names its key; an environment
  variable with that name comes first. A Linux server without a desktop has no such
  store: the commands refuse, nothing is written into a file, and the environment variable is the way. Each installation has its own entries.
  See [OS_KEY_STORE.md](docs/security/OS_KEY_STORE.md).
- `pados abilities`: one list of what PADOS can do now (kinds of work, skills, MCP tools, models), read from the registries that decide it.
- `pados goal list | show | add`, `pados schedule list | show | pause | resume`, `pados research list | show`. Confirming, approving and
  accepting stay in the Control Center.
- `pados connectivity configure | show`, and one default place for the connectivity file and the list of machines. `pados machine list`
  no longer stops with `PADOS_MACHINES_CONFIG_REQUIRED` in an installation. From the source it still does, and never writes into an installed PADOS.
- The settings `PADOS_EMBED_PROVIDER` and `PADOS_EMBED_MODEL` are gone: they were shown and changed nothing. PADOS now shows the
  installed model of the search by meaning. A line with the old names in a configuration file is ignored.
- `pados storage delete-records REJECTED_ARTIFACT_PAYLOAD` deletes the stored content of results that failed or had the wrong form, after
  the retention window. The record of the result and a tombstone stay. It refuses while work is running, and sets the files aside first: a new
  result that uses the same content gets its file back.
- **Changed for PADOS started from its source:** runs of the development factory, the record and configuration of the exclusive model session, working
  copies of project checks, logs and backups are in `runtime` of its own folder, not in the folder of an installed PADOS. End an exclusive session before you update. To keep earlier
  runs, move `factory` and `exclusive-inference` from the installed folder to `runtime/local`. An installation changes nothing.
- `pados storage records` and `pados storage delete-records KIND`: old records of the connection history, of the last checks of compute
  nodes and of Herdr can be deleted after their retention window, with a preview and the typed name. Each deletion is recorded in a file
  that no command deletes, before it happens; a file that PADOS did not write is refused. Evidence, receipts, approvals and
  audit records are refused.
- Ordering search results again with the installed model was measured on a public set of 300 Chinese questions. It made the order
  worse (right document first: 0.893 instead of 0.947), so the reranker stays in SHADOW.
- `docs/architecture/UNREACHED_MODULES.md` lists the code that no page, command or work reaches, and a test keeps the list true. README
  and ROADMAP no longer present Capability Pack V1 as the way to add abilities.
- New kind of work **A3 problem solving report**: like the 8D report, from facts a person enters; what is missing stays open.
- New kind of work **Evidence pack**: facts with a quote whose place in the exact document version is checked, and facts that
  say different things about one topic. A quote counts only as whole words and whole numbers, and not when a negation stands directly
  before it; the report shows the words around it. It uses no AI and never decides which source is right.
- **Security, programs of this computer:** on Windows, PADOS looked for `codex`, `claude`, `nvidia-smi`, `docker`, `git`, `ssh` and the
  PostgreSQL programs in the current folder first, so a file of that name in a project ran when PADOS was used inside it (for example
  by `pados worker list`). Only absolute entries of the PATH count now, and a test reads the source for new places. Agents get a PATH
  without the project's folders.
- The commands `ruff_check` and `pytest_targeted` no longer run directly on this computer, where they ran code of the project. The
  kind of work "Run this project's own checks" does that in the sandbox.
- New kind of work **List the classes and functions of Python files**: reads the project folder, runs nothing.
- **Changed:** the report of exact quotes finds whole words and numbers only: `part` no longer finds `parts`. It has version 4; a
  request approved for the earlier version has to be asked again.
- **Security, development factory:** PADOS started the Python of the project's environment outside the sandbox to ask where it lies.
  A `.pth` file, `sitecustomize.py` or a prepared interpreter in the project could run code there. It is no longer started: PADOS
  reads `pyvenv.cfg`. Programs that lie in the project folder are not started outside the sandbox either, and settings of the
  repository that name commands (merge drivers, filters, hooks, fsmonitor, `core.sshCommand`) are overridden. **Changed:** the Python
  of the Microsoft Store and pyenv switchers are refused with `PLAN_PYTHON_UNUSABLE`; name an installed Python.
- **Changed:** a plan with up to 40 steps no longer has to fit 2,000 characters. A long plan is kept whole with its goal; the
  request names it by id and digest, the approval still covers the complete content, and the page shows all of it.
- **Changed:** the address of another computer is refused when a model connection is added or enabled, with the way that works
  (a compute node on that computer). Before, it could be saved and every call was refused.
- **Changed:** Codex and Claude Code are no longer listed as workers of work requests, which always refused them. They are
  listed as programs of the development factory.

### The Remote console on the phone

- A task sent from the phone arrives as a **draft** in "Waiting for me". Choose the kind of work and its inputs in the Control Center:
  that makes a normal request with its own approval. Before, such a task could never run. A draft can also be put aside.
- The task view shows what is stored: the stage and the next step, jobs with their worker, file names with SHA-256, and
  receipts. The fixed texts "not assigned" and "not recorded" are gone. Paths, commands and file contents are never sent.
- New views **Jobs** and **Projects**, with pause and cancel for an actor with `may_control_jobs`. A run is continued only at
  the home computer. Projects are shown by name.
- An action whose answer was lost is said to be unknown; after the reconnect the console names the state of the Home Base. The
  same task sent again makes no second one.
- **Changed:** a remote actor now sees every task loop of its projects, also those started at the home computer. A result is
  named by the title of its request.
- **Changed:** for a project above INTERNAL no text reaches the phone: project name, sent words, titles, file names, notifications.
  The level now and the level at the time of the work both count. Before, some of these were shown.
- **Changed:** the `projects` list of a remote actor is the only opt-in for tasks from the phone; `project_workspaces` is optional.
- An actor can have 20 open drafts in a project. Words from the phone are cleaned of invisible characters and shown as a quote that
  names the actor, also in the approval. Cancel ends a step that is running. Refused pause and cancel requests are in the audit.
- A second pause or cancel while the same one still waits for the run is refused at once, also in the Control Center.
- **Changed:** `POST /remote/v1/jobs/{run_id}/pause` and `/cancel` now act on task loops; before, they were always refused.
- **Changed:** `GET /remote/v1/nodes` lists only authorized nodes that the actor's projects may use.
- Tasks sent before this version appear as drafts.

### Tools that write Chinese on Windows

- A step no longer breaks when its tool writes UTF-8 on a computer with another code page (cp950 on a Traditional Chinese Windows).
  The output is kept as evidence; a byte that cannot be read becomes a mark.

### Accept results with your own key

- **Accept or reject a result in the Control Center** with Windows Hello, a passkey or a USB security key, on **Waiting for
  me** and on the run. No remote configuration is needed any more. Register a key on **This browser & devices**; the
  first one counts after you type a code at a terminal (`pados key confirm`), every later one after you approve it with a key
  you have, and so is renaming or revoking a ready key in the browser. `pados key list | revoke | reset` manage the keys; `reset` revokes all of them. See
  `docs/identity/ACCEPTANCE_KEYS.md`. Tested with a software authenticator only: `NOT_LIVE_VALIDATED` with real devices.
- `pados remote init | serve | status` set up, start and show the Remote console. This computer only by default; another
  address needs a private address and https. It accepts the same keys. It does not start while another program answers at
  `localhost` on its port, and behind https it gives nothing over plain http.
- **Changed:** `pados up` prints `http://localhost:<port>` instead of `127.0.0.1`, because browsers give no key to a number.
  Both work, but a pairing belongs to one of them: pair again once. The server also listens on `[::1]`.
- **Changed:** `pados init` asks whether a browser may be paired; Enter means yes. With `--non-interactive` or `--yes` it stays
  off unless `--browser-pairing` is given.
- **Changed:** no other page can show the pages of PADOS in a frame.
- **Changed:** a proof of a key that was revoked in the meantime no longer accepts anything.

### A document collection for years

- **Knowledge** page: import a whole folder. PADOS shows first what is new, changed, unchanged or refused; choosing the same
  folder again brings only new and changed files, as new versions. It goes on after an interruption and deletes nothing. The
  same at a terminal: `pados knowledge import-folder <path> --project <id>`.
- Original files can be kept for each project (off by default). A quotation then opens at its place in the PDF or text. Kept
  files are in the backup and on the storage page, respect the storage budget, and go with the last version that needs them.
- Review dates with a "Needs review" filter, search by title, and removal of old versions that nothing refers to, after a preview.
  The search for references is repeated under locks; a change since the preview removes nothing.
- A changed file never ignores a stricter level that was chosen for the import: a person raises the document or keeps its level.
- The old corpus page leads to Knowledge. Documents that belong to no project can be added to one, with a level you choose.
- **Memory** page: search by meaning with the installed local model, joined with the word search. A vector goes when the text
  of its memory changes or the memory is deleted.
- Relationships: both documents are found by title instead of from the first 100. The Obsidian export has a project map
  (`Project map.canvas`, JSON Canvas 1.0).
- Migrations `20261224_0022_library` (corpus) and `20261224_0029_library` (operational), both additive. **The corpus
  database has to be migrated** before the Knowledge page works again.

### Finding the way back, search in texts, whole projects

- The open conversation, memory record and search are in the page address: reload, back and a link on the same computer bring
  them back. The address holds ids and the words of a search that was run, never text of a conversation, memory or document.
- Search also finds passages inside knowledge documents and memory records, project by project, up to a level that you choose.
  It says what it left out. A result opens the item itself.
- After an approval the page leads to where the work starts. A proposed project decision is answered on the Memory page
  instead of at a terminal. Factory entries open their run.
- **Today** shows a summary from counted facts (no AI), every project with its progress, projects without any record for 14
  days, date conflicts between projects, and keeps the order that you set. The project pages show the progress of a project.
- After a failed run the goal offers a new plan from what is left. It needs its own approval.
- Work map: the advice "approve", "start" and "make a plan" has a button, evidence opens, and the list works with arrow keys.
- **Changed:** "New work request" and "Work request → run" are one page; old addresses still work. Records of the older
  project-goal engine that nothing can answer no longer count as decisions that wait for you.

### Pictures and model downloads

- **Pictures in AI Chat**, from this computer or from the project folder, for models that are known to see them: the runtime says
  so, or the model named the digits of a picture made for the check. Place, camera and author are removed before a picture is
  stored. A photograph that is stored on its side is drawn upright first, so the model gets the pixels you see. A cloud model gets
  a picture as it gets text: by an approved offer, or because you chose that model yourself.
- **Describe or read pictures with a local model**: a new kind of work request. The approval names each file and is bound to its SHA-256.
  It makes a draft, never a result to accept. A schedule can ask for it too.
- **`pados model pull`** and the Models page download a model from Ollama's registry, or a GGUF file from an https address with a
  SHA-256. Size, licence and disk space come first; a download can be cancelled and resumed. Starting one needs a person at the
  terminal or the control token. A downloaded model is not measured and not authorized.
- **Pictures made by a model**, with a server on this computer that speaks the OpenAI images endpoint. Off until you add one.
  Tested with a simulated server only.
- `pados runtime configure --projector` starts llama.cpp with a projector file, and counts its memory. The file is part of the
  model's digest: another projector needs a new measurement and authorization.
- The Models page says which of these work on this computer and why the others do not.
- **Fixed:** no model that a newer Ollama (seen with 0.40) had downloaded could be measured (`LOCAL_MANIFEST_DIGEST_MISMATCH`).
  That version keeps the publisher's manifest in another folder.
- Migration `20261224_0028_pictures` (one new table).

### Development factory, suggested tasks and memories in work

- New page **Development factory**: write a plan from words with the local model or by hand, edit it, ask for approval; follow a
  run with its checks, review findings, receipts and change; start an approved run, stop it, discard it. Approvals and
  decisions stay at a terminal and the page shows the command: `pados factory approve` is new.
- A run started from the page works in its own process, survives the page and goes on after a restart of the server.
- `pados factory pr RUN` opens a **draft** pull request through the installed `gh` after a typed confirmation. It never merges,
  forces or writes to the default branch.
- The factory reads the project's level and state again before every call of a worker or reviewer and before a push. A project
  that was raised, archived or deleted, or a database that does not answer, stops the run without sending anything; it can go
  on later. **Changed:** `pados factory start`, `run` and `pr` therefore need the database.
- `pados factory pr` reads the repository on GitHub again right before the push and before the draft, refuses changes to files
  that GitHub or a build service obeys and keys in the title or text, and says that GitHub can run the code at once.
- **Suggest tasks** on a goal: the local model proposes tasks, kinds and dependencies. Only the rows that you choose are saved.
- **Changed:** steps that use a model get the confirmed memories that fit the task instead of only the 12 newest, and memories
  of the kind "procedure" too. The run lists what its model was given and offers the memory candidate of an accepted result.
- **Changed:** plan and agent text is shown with every invisible or reordering character as an escape, in the terminal and on
  the page.

### Search by meaning

- An installed PADOS can now search project knowledge by meaning, in Traditional Chinese and English:
  `pados model embedding status | install | remove`. The engine and the model are an optional download of 344 MiB on Windows
  (358 MiB on Linux), not part of the package. The command shows files, sizes, sources and licences and asks first. It
  downloads only pinned files, checks their SHA-256, goes on after an interruption, and also installs from a folder.
- The model is now `snowflake-arctic-embed-m-v2.0` (Apache-2.0) instead of an English-only one. **Existing vectors are not
  used any more:** install the new model and choose Reindex. The Knowledge page offers it. No database migration.
- A model that fails during a search no longer ends it with an error; the search goes on by keyword and says why. A search
  no longer waits for a whole import that is being indexed.

### Analysis, charts and Office files

- New kinds of work, each with approval and real files: **DEMATEL**, **DRSA** decision rules, **fuzzy cognitive map**, **data
  summary with charts**, **quotes from documents**, and text or tables as **Word, PowerPoint and Excel** files. A table is an
  imported Excel or CSV document, or pasted from a spreadsheet. A missing or unreadable value is named by its cell, for a
  pasted table before the approval; nothing is filled in. No PDF: see `docs/product/WORK_KINDS.md`.
- **PowerPoint import** into the project knowledge, with the slide number as the place and speaker notes labelled.
- Files of a run open in the file viewer: reports, tables and charts. Office files can be saved.
- **Fixed:** an imported CSV with empty cells was refused or read as uncertain when it was turned into a table.
- **Fixed:** starting work while another run of the project was unfinished gave an internal error. It says now that the
  other run must be finished or cancelled first.
- **Tables are read exactly.** An import now also keeps the cells of Excel and CSV files and the lines of text and Markdown,
  next to the search text. Import a file from before this version once more before you use it for a table or an Office file;
  PADOS asks for it. `0,5` is not a number, and a `1,234` that can be read in two ways is refused with its cell.
- A run that made files but has a remark can be closed as seen. Its files stay, it does not count as completed, and the next run
  of the project can start.
- **What separates the cells** of a CSV file or a pasted table is no longer guessed. When it is not certain PADOS asks, and the
  report names the sign. Reports also say that formula values are as last saved, and how many hidden rows and columns they include.
- **Fixed:** the 0 that some programs write for a formula they never calculated was taken for its value. Such a file is now
  refused with the cell. Files that an earlier PADOS imported have to be imported once more before tools can use them.
- **Fixed:** merged cells in an Excel table were counted as empty cells, so groups and rules came out wrong. Such a table is now
  refused with the place; a merged title above the table is left out and named. A length of time (`[h]:mm`) was read as a number
  of days; it is now shown as `36:00:00` and is no number. A lone `1.234` in a file with semicolons is refused as ambiguous.
  **Files imported before have to be imported once more** before tools can use them.
- **Fixed:** a fuzzy cognitive map that settles in ever smaller swings was called a cycle, and one that starts to move very slowly
  was called converged (method version 5).
- `markdown-it-py` (MIT, already installed through another package) is now a direct dependency.

### Schedules and research

- **Schedules** page: ask for the same work again at a time (once, daily, weekly, with a time zone) or when a document gets a
  new version. A schedule only asks; every request needs its own approval and then starts by itself. At most one request of
  a schedule waits; an unanswered one closes after the chosen hours. Migration `20261224_0027_schedules` (additive), setting
  `PADOS_SCHEDULES_ENABLED` (default `true`). Today, Live runs and Waiting for me show scheduled requests.
- **Research** page: a question with hypotheses, exact document versions, a step budget and stop rules. Four work kinds find
  passages, check quotes word for word, compare hypotheses and write a report. A citation without a checked source never
  reaches the report. Experiments are not run. See `docs/product/SCHEDULES_AND_RESEARCH.md`.

### Memory and Obsidian

- An accepted result proposes one memory with its evidence (result, run, receipts). It is a candidate: a person confirms it. A
  failure does not affect the acceptance; the result is listed on the memory page and can be proposed again.
- **Memory** page (zh-TW and English): filter, search, evidence and history, notes, replacements, decisions, decline. Confirming,
  retiring and answering a decision need the control token.
- Memory search finds Chinese text, for people and for the context of workers.
- A memory whose source file, evidence file or accepted result changed is marked STALE when it is read or checked.
- **Obsidian** page: a project as linked notes, as a ZIP or in the folder `PADOS_OBSIDIAN_VAULT`
  (`PADOS_OBSIDIAN_MAX_CLASSIFICATION`, default `INTERNAL`). Edits come back as proposals only, with a preview and conflict detection.
- **Fixed:** the Obsidian plugin could not load: its built file contained TypeScript. It now refreshes the notes, lists open
  decisions and submits work requests. See `docs/product/MEMORY_AND_OBSIDIAN_GUIDE_zh-TW.md`.

### Knowledge search and AI Chat

- **Fixed:** knowledge search read only the first 24 terms of a question, so a long question lost its end; in Chinese that
  was after about 25 characters. The rarest words are used now, and a large project ranks before it cuts to 2,000
  passages. For 12 long Chinese questions the right section is now always in the first three results, and first for 0.83 of
  them with the new model (before: 0.17). Passages with equal scores keep the same order after a new import.
- A follow-up question in AI Chat is searched together with the question before it. Sources from the knowledge base open
  their passage, and documents of the knowledge base can be chosen as context.
- A long or full conversation can go on in a new one with a summary by the selected local model, which you read and change
  first, or with the last questions and answers without a model. New routes:
  `POST /control/chat/conversations/{id}/continue` and `.../summary`.
- **Fixed:** the local-model step of a worker cut its input in the middle of JSON. It leaves out whole items now, by the
  window of the model, and says how many. Graph context shortens a text that is too long instead of dropping it.

### Planning

- Tasks have a start date, a due date, a priority, a milestone and an owner name; goals have dates. Migration
  `20261224_0025_planning` (additive). "Overdue" is computed and never stored.
- New pages: **Today** (all projects, with a suggested order by fixed, stated rules), **Board** (columns are the real task
  states; only a move the service makes is offered, any other says why), **Timeline** (chart and table, with dates that
  contradict each other) and **Search** (names of projects, goals, tasks, documents, results and memories).
- Goals and tasks can wait for, or be related to, those of another goal or project. Circles are refused across projects. A
  project of a higher classification shows no name on the other side.
- Projects can be renamed, archived and restored. An archived project refuses changes to its goals, tasks and plans.
- A project's plan can be exported as JSON and imported after a preview, as drafts and without execution state. Tasks can
  be exported as CSV that runs no formulas.

### AI runtimes, cost and cloud

- **Exclusive Inference Mode can be used.** While a session runs, its model is the connection `exclusive-session`; it can be
  measured, registered and authorized like every local model and then used in AI Chat and governed tasks. Every other model
  call stays refused. The Models page shows the check, what would be paused and the exact command; it cannot start a session.
- **Monthly spending limit** per gateway, checked before each call and shared by all PADOS processes. A gateway with a limit
  but no price gets no calls.
- **Model suggestion** in AI Chat with its reasons. Governed tasks choose the most suitable authorized model instead of the
  first, and change once to another local one when the first fails before it answers.
- **Cloud offer** in AI Chat when no local model can answer: address, what leaves, level, cost and limit. Each question needs
  your approval and leaves an audit record.
- **Add a cloud API** in the OpenAI format without writing a contract file. PADOS takes the name of the key's variable only.
- **Changed:** AI Chat never preselects a gateway. Claude Code and Codex are shown as found but without work requests. The
  unused adapters `providers/claude_adapter.py` and `providers/codex_adapter.py` were removed.
### Control Center

- It opens on **goals and tasks** instead of the document workspace, which is now a page of the **Advanced** group.
- **Every page has an address** (`#/goals?project=…&goal=…`): reload, back and forward keep the page, and a link can point to a
  project, goal, run or document. Text that was not sent is not lost without a question.
- **Navigation by task**: planning, decisions and runs, knowledge, AI, settings and state. Overviews and single-step pages that
  repeat a function of another page are folded under Advanced; none was removed.
- **First steps**: a checklist computed from the server's state (paired, project, document, measured model, goal). It can be hidden.
- **States in words**, in both languages, with the code in the tooltip, and dates in the language of the page.
- **File viewer** for run evidence, project Markdown and staged PDFs: text, Markdown, JSON, CSV, images and PDF (drawn by the bundled
  `pdfjs-dist`; links and scripts do nothing), other types as a download. Two new read routes, which a paired browser may call:
  `GET /control/jobs/{job_id}/artifacts/{artifact_type}/file` and `GET /api/corpus/batches/{batch_id}/file`. Both check the
  recorded SHA-256; a worker's handoff and artifacts that look like they hold a secret are refused.
- **Pair another browser** from the page with the control token, typed for that one request. A paired session still cannot
  create pairing codes.
- **Accessibility**: skip link, focus and title follow the page, dialogs keep and return the focus and close with Escape, search
  boxes keep the focus while results load. Light and dark colours are checked for WCAG AA contrast; the light theme is no
  longer an inverted dark theme. New development dependency `axe-core` checks every page.
### Runs without an open page, and more kinds of work (branch `inc3/execution-path`)

- A run that you approved and started goes on in the server when the browser is closed, and after a restart. The page only
  shows it. The server approves nothing and stops for a decision, a pause, a cancel or a limit. The monitor and
  `/health/ready` show its state. `PADOS_STEP_DRIVER_ENABLED=false` turns it off.
- Cancel ends a running command or model call. Temporary failures of a plan's steps are retried within a limit.
- **Fixed:** an approved work request was lost when its page was closed. It can now be opened, started or asked for again
  from the project, the decisions and Problems & recovery.
- New kinds of work for requests and tasks: documents to Markdown, spreadsheet to CSV, 8D report. Each makes files with a
  SHA-256 that can be read and saved on the run's page. Packs can register more: `docs/product/WORK_KINDS.md`.
- A summary can use imported project documents, bound to the approved version.
- A goal shows its progress, and you can mark it achieved or partly achieved. PADOS never does.
- **Fixed:** "New work request" made a request that nothing could run. It now opens the working path.
- Work requests: the web no longer builds the plan. `POST /control/projects/{id}/work-requests` does, on the server.
- Migration `20261224_0026` (one column with a default).

### Second computer

- **Devices.** `pados node init`, `add`, `authorize`, `revoke`, `remove`, `list` and the page **裝置 (Devices)**: add another
  computer without editing JSON, see its models, measured RAM/VRAM and last contact, and let it work for named projects.
  Authorizing needs a terminal on the home computer. See `docs/local-compute/ADD_A_SECOND_COMPUTER.md`.
- Approved model steps (**summarize**, also with project documents) can run on a device, by a rule per project that explains itself. `CONFIDENTIAL` and
  `RESTRICTED` work stays at home. `PADOS_PRODUCT_LOOP_PROVIDER=COMPUTE_NODE` uses a device for the product loop.
- **Lost connection:** the page says 連線中斷，等待裝置, PADOS asks again for the same request, and one result is recorded. A
  device that was restarted reports `INTERRUPTED`; a step of a plan is then tried once more.
  Waiting work can be cancelled, a cancelled run ends its job on the device, and a restarted server finds the job again.
- **An approval names the devices** that the project's rule allows at that moment, each by its id and the SHA-256 of its
  certificate. If the rule is widened afterwards, nothing is sent for that work (`DEVICE_NOT_COVERED_BY_APPROVAL`). Approvals
  from before name no device. The product loop holds to the same: `pados node approval-line` prints the text that its approval
  needs. That text says that the work goes to the device in any case; one that allows a device only if this computer has no
  ready model does not cover a product run.
- **Taking back counts at once,** also for work a device already has: revoke, remove, the rule, the approval and the levels
  are read again before every send, while the device works, and before its answer is accepted.
- Only the objective, the request and its documents go to a device; no facts, decisions, failures or memories. A schedule's
  approval names the devices too; drafts of a research campaign stay on this computer.
- **Pictures never go to a device,** whatever the rule says (`DEVICE_TAKES_NO_PICTURES`): a device gets text only and would
  describe what it never saw. The approval of such a step names no device.
- A device deletes an answer when it is recorded at home, and after an hour in any case. A join code that nobody used ends after an hour;
  `pados node rotate` makes a new one and refuses the old one at once. Size, form and time of a device's answer and the connections to a device are limited.
- The page of a plan and "Waiting for me" show the whole text of an approval; before, a plan was approved without it.
- **Changed:** a device is reached with TLS and its own pinned certificate. Plain HTTP is refused beyond this computer, so a
  device of an earlier version at a LAN address must be set up again with `pados node init` and `pados node add`.
- A model server at a LAN address is now marked as not usable when it is added; it was saved without a word and never called.
- `pados restore --activate` switches an installation to what was restored and lists what is left to do by hand; `--switch-back` undoes it.
- `scripts/acceptance/device_acceptance.py` and `docs/operations/DEVICE_ACCEPTANCE_RUNBOOK.md` for two physical computers.
  Not yet done with real hardware, and exo was not tested either: `NOT_LIVE_VALIDATED`.

### Installed package

- **Fixed:** an installation had no proof database, so no plan could be submitted, approved or run. `pados init` now makes
  and migrates `<name>_proof` as well. For an earlier installation see `PROOF_DB_UNCONFIGURED` in
  `docs/install/TROUBLESHOOTING.md`.
- `pados device | model | runtime | memory | project | exclusive | factory | ...` now work in an installation.
- **Fixed:** an installation wrote artifacts, pairings, model connections and saved settings into the program directory of
  its version. They were out of reach after an update, and `pados uninstall --apply` removed them. They are in
  `PADOS_HOME/data` now, and `uninstall` refuses while such files of an earlier version exist (`OWNER_FILES_IN_RUNTIME`).
- **Fixed:** the settings page could not change the log level of an installation.
- **Security review, second round.** Content of a removed document keeps its level in the project folder until it is
  imported again. A chat question that waited is checked again right before it is sent (`CHAT_SOURCES_CHANGED`). A model
  server counts as ready only if the program that answers is the one PADOS started, and stopping it also ends programs
  that it starts at the last moment.
- **External integrations** (外部整合) page and `GET /control/integrations`, read only: what is configured, missing or refused
  for Entra ID, Google, the enterprise gateway, WebAuthn, ClamAV, private documents and model APIs, what each was tested
  with, and configuration templates.
- `scripts/acceptance/external_acceptance.py` and `docs/operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md`: your own acceptance of a
  real service, with an evidence file. A stand-in can only end as `SIMULATED_PASS`.
- **Security review, third round.** A restored database never goes on naming a folder of the original installation, also
  when that folder was empty. Places in a backup manifest cannot leave the restored files. Installations with a very long
  database name can be restored. A gateway call is checked before every retry, and an answer that is kept in the history
  still depends on the sources of answers that were dropped. Staged uploads belong to this account only.
- **Security review, fourth round.** A backup that could not be restored is never called created; folder names with unusual
  spaces work. PADOS starts model servers at `127.0.0.1` only. A conversation takes about 200 questions, then a new one starts.
- **Fixed (Linux):** a program that a model server started just before it was stopped could stay running, and the launcher
  said "stopped" before the programs had ended.
- **Fixed:** Mission Control showed WARNING for "degraded" and "blocked" when neither was the case, the dashboard said "no events"
  while it was loading them, and events without a status were called UNKNOWN. Two pages were too wide on a phone.
- The Control Center has its own title instead of the title of the document workspace.
- The package builder refuses web pages that were built for another address (they would be blank).
- A proposed project decision can be answered in the terminal: `pados memory decision-answer`.
- **Fixed:** a form that was sent again after a change was refused as a conflict for as long as the page was open.
- **Fixed:** backups did not contain the project folders that PADOS makes, and a restored installation looked for evidence
  and projects at the paths of the old computer. Both are restored now, the databases name the new places, and
  `pados restore` prints the settings to use.
- Core no longer imports capability packs. Project knowledge gets OCR, Office reading and the local model through a typed
  port that the packs register as an entry point (`pados.knowledge_tools`). **In a source checkout, run `pip install -e .`
  again**; until then Word, Excel, CSV and scans answer `KNOWLEDGE_TOOLS_NOT_INSTALLED` and search works by keyword.
- `pados init --browser-pairing`. A `.env` in the current directory no longer affects an installation.

### MCP, skills and external runtimes

- `pados mcp serve` lets Claude Code, Codex or an IDE read projects, goals, tasks, open decisions and knowledge with evidence ids,
  and submit task drafts that a person reviews. Each program gets its own token (`pados mcp client add, list, revoke`) for named
  projects, up to a data level (default `PUBLIC`, never `RESTRICTED`), with an end date. Every call is in the event log.
- `pados mcp server | tool | step`: PADOS can call one tool of an MCP server that you registered. The tool is approved with its
  exact description and schemas, each call needs its own approval in the Control Center, and the server runs in a container.
  PADOS cannot keep a server from reading your files or using the network.
- `pados skill`: reviewed Markdown instructions that a development factory plan may choose by digest.
- `pados external`: turns on the REA and OpenMAIC adapters. They were tested with stand-ins only (`NOT_LIVE_VALIDATED`).
- New page **Extensions** (擴充功能) and `GET /control/extensions`, read only. Guide: `docs/capability/MCP_SKILLS_AND_RUNTIMES.md`.
- **Security review.** Skills with any character that draws nothing are refused (variation selectors, fillers), and the terminal
  shows such characters escaped. MCP clients get a fixed title for an open approval, never its text. Compressed answers of MCP
  servers and of OpenMAIC are refused. A step stops when the project's data level changed after it was proposed. Network paths in
  a server's command are refused, and files named as `--name=file` are pinned. `mcp server enable`, `external enable` and
  `external learn` need a person at the terminal. The browser's approval dialog says when it shows only part of the text.
- No new dependency and no database change. Backups do not contain the new settings (`PADOS_EXTENSIONS_DIR`) yet.

### Security review fixes

- Document text of the corpus routes needs the control token or a paired browser; pages without a credential answer only to
  a loopback `Host`. The table explorer no longer shows conversations or sign-in records.
- AI Chat checks again whether the sources of earlier answers may still be sent.
- **Fixed:** loggers created while PADOS starts did not redact secrets and ignored the log level.
- Development factory and model servers: see `docs/security/DEVELOPMENT_FACTORY_SECURITY_REVIEW_2026-12-23.md`.

### Review fixes (branch `inc2/review-fixes`)

- AI Chat: a call that never reached a model leaves no usage record, and a call without an answer has unknown tokens and
  no cost. Saved conversations stay readable while the models cannot be listed.
- Problems & recovery: an unfinished factory run is "not finished, state unknown" and is not counted as a problem; failed
  jobs leave the list after 14 days; a shortened list says so.
- Stopping PADOS no longer waits for document imports; unfinished ones are reported as interrupted and can be retried.
- Backups include the settings saved on the settings page (`owner-settings/settings.json`). Older backups still restore.
- Restore gives PostgreSQL only bytes that were checked, also when the backup is exchanged while it runs. A readable backup
  needs space for a second copy of its largest dump during the restore.
- Moving a backup to cold storage makes the copy durable, checks the original again and deletes only the files of the
  preview. `COPIED_ORIGINAL_KEPT` now has a `reason`. Junctions are no longer taken for backups.
- `python -m pados.install backup` refuses while the PADOS API answers (`SERVICES_RUNNING`), also in a checkout. Passphrase
  changes and moves of one backup exclude each other (`BACKUP_BUSY`).
- On Windows the recovery key file is readable by your account only, whatever the folder allows.
- Sign-in records: a new spool file and batch survive a power loss, a link in their place is refused, and only the short hash
  of a session is ever written.
- The traceback of a server that fails is redacted in the launcher's file as well. Storage cleanup no longer removes the empty
  folder of a restore that is just starting.

### Project knowledge

- New page "Knowledge" for a project: import PDF, Markdown, text, HTML, Word, Excel, CSV and JSON, search with evidence that
  opens the page, lines, cells or JSON path, versions, relationships, reindex, and removal with a preview. Pictures and
  scans need a Tesseract that you install; OCR ran live on Linux only.
- One document may belong to several projects. Content is stored once; each project has its own title, tags, notes,
  level and versions, and cannot learn that another project has the same content.
- **Migration `20261223_0021` on the corpus database.** Run `python -m pados.install migrate` and make a backup first.
  The downgrade refuses when it would lose data.
- **Changed API:** `/api/corpus/documents/{id}`, its `/versions` and `/pages/{n}`, and `/api/corpus/evidence/{id}` need
  `project_id`.
- New settings `PADOS_KNOWLEDGE_*`. Formats, limits, error codes and measured search quality:
  `docs/product/KNOWLEDGE_BASE.md`.

### Operational management (branch `inc2/ops`)

- `pados backup --encrypt [--recovery-key]`: one file that only the owner's passphrase or recovery key opens (Argon2id,
  AES-256-GCM). `--change-passphrase`; old unencrypted backups still restore. New dependency: `cryptography`.
- 維運 (Operations) page and `/control/operations/*`: health, storage per project, cleanup preview, backups, logs, metrics
  and sign-in records. Deleting needs the control token; a paired browser sees the command.
- `pados storage cleanup | move-backup`; `pados doctor` names interrupted updates, restores and backups, full disks and
  damaged files.
- Sign-ins, refusals and revocations are recorded in the append-only table `identity_audit_events` (migration
  `20261223_0023`).
- Every log is limited in size and number (`PADOS_LOG_DIR`, `PADOS_LOG_MAX_BYTES`, `PADOS_LOG_FILES`). Secrets are removed
  in one place for logs, errors, metrics and diagnostics.
- `GET /remote/v1/health`, checks of the learning files, a Grafana dashboard, and
  `scripts/release/observability_check.py`, which runs the real promtool and Prometheus.
- Fixed: a database password with URL characters such as `@` or `/` did not work. Metric counters above a million were
  rounded. `scripts/start.ps1` started the API without the start-up refusals
  of `pados serve`. Removed: `scripts/package_release.ps1`, which nothing called.

### AI runtimes, model management and AI Chat (branch `inc2/runtime`)

- **AI Chat** in the Control Center: conversations about a project with a model authorized for it, streamed, with stop,
  reload, ask again, project documents as context, checked references and a usage record per answer. Answers are
  unverified model output; the chat cannot start work. "Create a work request" opens a draft for the person.
- **Models** page and `pados model measure`: any discovered local model can be measured; the page shows the exact next
  step. Authorizing still needs a person at the terminal. New `pados model authorize-gateway`.
- llama.cpp and OpenAI-compatible servers are governed runtimes. `pados runtime configure | start | stop | status` runs
  a llama.cpp server; PADOS stops only what it started.
- Connections can be added and removed in the Control Center (control token only; removal is refused while in use).
- Model calls reserve the GPU across processes, with a bounded queue. New settings `PADOS_MODEL_QUEUE_LENGTH`,
  `PADOS_MODEL_QUEUE_WAIT_SECONDS`, `PADOS_CHAT_TIMEOUT_SECONDS`.
- **AI capacity & usage** page. A cost appears only for a price that you entered.
- Exclusive Inference Mode accepts split GGUF files, verifies every part, and refuses a model that does not fit into the
  available memory (`MODEL_DOES_NOT_FIT`).
- Operational database migration `20261223_0022` (additive). Back up that database, then run
  `alembic upgrade 20261223_0022` on it before the first start.

### Final convergence sprint 2026-12-23 (branch `feat/final-convergence-sprint-20261223`)

- The daily work loop in the Control Center: goals, tasks, subtasks and dependencies, plan and run, an interactive work
  map, live runs, one queue for every waiting decision, recovery, and settings, with grouped navigation (a menu button
  on a phone). Migration `20261223_0024` adds the task drafts. New setting `PADOS_SETTINGS_FILE`: a file for five
  settings the owner may change on the page; it ranks below the environment and above `.env`. The page language and a
  dark or light theme are now kept in the browser. Guide: `docs/product/WORK_MANAGEMENT_GUIDE_zh-TW.md`.
- Development factory (`pados factory draft | show | start | run | status | decide`): a local model drafts a plan, a
  person approves it, Codex and Claude Code work and review each other, checks run in a sandbox, HIGH risk results wait
  for a person. Never merges or pushes. Two independent security reviews; all findings above "low" are fixed.
- Local AI in the Control Center: "Summarize a text" runs the authorized local model and shows an unverified draft that
  cannot be submitted for acceptance. New `pados model list | register | authorize | revoke`; authorizing needs a person
  at a terminal. The model prompt now carries the text of the approved request (it only had the step title).
- Files capability pack: governed reading of Office, spreadsheet, code and Git data (`docs/packs/files/`).
- Local runtime: a circuit breaker per Ollama endpoint (`LOCAL_RUNTIME_CIRCUIT_OPEN`), and answers to a constrained JSON
  request are validated against their schema.
- Remote: the `malware_scanner` setting was accepted and ignored. It now runs ClamAV, and an unsupported value or a scan
  without a verdict is refused.
- Restoring a backup set works when the PostgreSQL client programs are 17 or newer and the server is older (found by
  the hosted CI: client 18, server 16).
- `/health/ready` reports whether each configured optional projection loads (component C17). Prometheus alert rules in
  `deploy/observability/pados-alerts.yml`, not yet loaded by a real Prometheus.
- Linux launcher `scripts/linux/start-pados.sh`; a CycloneDX SBOM in every npm runtime package.
- Dependencies: pypdf 7 and fastembed 0.10 are allowed (the content of PR #40 and #41). The locks move to pypdf
  7.4.2, vite 7.3.8, vitest 4.1.12 and jsdom 29.1.1, for the alerts listed in the security register.
- New setting `PADOS_PRODUCT_LOOP_CODEX_UNELEVATED_SANDBOX` (off): lets the product loop's Codex write its workspace on
  Windows, with the disclosed limits of that sandbox.
- Earlier commits of this sprint: Job Object isolation for OCR and PDF workers, Windows SID operators, lease renewal,
  transient corpus retry, exclusive inference mode, reranker in SHADOW, product backup and restore scripts.

### Windows launcher, zh-TW operating guide and product acceptance report (docs PR on the #35–#38 stack)

- `scripts/windows/Start-PADOS.ps1` (and `Start-PADOS.cmd`), Windows PowerShell 5.1:
  - finds the checkout and checks the venv, npm, `web\node_modules`, `.env`, PostgreSQL reachability and free ports,
    printing the exact one-line fix for each problem;
  - starts `pados serve` and the Vite dev server, with logs in `runtime\logs\` and PIDs in
    `runtime\local\pados-launcher.json`, waits for `/health/ready`, opens `/operator.html` and prints the pairing
    command;
  - `-Status`, `-Stop` (stops only processes it started, checking PID and start time) and `-DryRun`;
  - never runs `pados init` and never edits `.env` or a database;
  - ready means each port is held by the launcher's own child (or a descendant) and `/health/ready` returns a
    PADOS readiness report (`pados.health.v1`); any failure or Ctrl+C during the start stops what was started;
    only closed codes from logs and health answers are printed;
  - Pester tests in `tests/launcher/Start-PADOS.Windows.Tests.ps1`: 34 passed (review fixes included).
- `docs/product/OPERATING_GUIDE_zh-TW.md`: from first start to rollback, with real UI labels, a plain-language entry for
  every common error code, and SYNTHETIC / LIVE / NOT_LIVE_VALIDATED marked per feature.
- `docs/product/PRODUCT_ACCEPTANCE_REPORT_2026-11-16.md`: acceptance items A1–A4, B1–B4, C1–C5, D, E and F1–F5 with
  status and evidence; the final validation section is still open.
- Architecture diagram `docs/architecture/public/product-convergence-2026-11-16.mmd`. Security register additions for
  identity, providers, the gateway and the launcher.

### AI providers and enterprise gateway adapter (draft PR #38)

- AI 模型與連線 (Providers) page and `/control/providers`: reachability and governed use (measured and authorized) are
  shown separately. The owner setup file holds env-var names only and can only narrow. Sessions may read, diagnose,
  enable and disable; `PUT` is token-only.
- `enterprise_gateway` compute-node backend, with these statuses:
  - ADAPTER_READY;
  - SIMULATED_E2E_PASS (15/15);
  - **ENTERPRISE_LIVE_NOT_VALIDATED**.
- A real governed local model run passed: `qwen3:8b` on Ollama 0.40.16, re-measured, with a temporary explicit
  authorization.

### Product work loop in the Control Center (draft PR #36)

- In zh-TW: create a project with a name only; Markdown documents; request → deterministic plan → approval → TaskLoop →
  Evidence → ResultCandidate waiting for the WebAuthn step-up.
- New routes: `POST /control/projects`, the project documents routes, `GET /control/projects/{id}/work` and the bounded
  evidence content. No migration.

### Work Map and Resources (Control Center, read-only)

- 工作心智圖 (Work Map): Project → Goal → Task → Subtask → Execution → Evidence → Decision as a mind map or list, from
  `GET /control/projects/{id}/work-map` (PROJECTION ONLY). New work still goes through the work-request and approval
  routes.
- 資源與儲存 (Resources): `GET /control/resources` measures RAM, model memory (configured loopback runtime only),
  PostgreSQL, documents, cache, evidence, execution growth, tokens and execution time, each with source, unit, time and
  MEASURED/UNKNOWN; storage budget (optional `PADOS_STORAGE_POLICY`) and a cleanup plan preview that never selects
  evidence, decisions, audit records or unique copies and never executes. See
  `docs/architecture/WORK_MAP_AND_RESOURCES_V1.md`.

### Unified Identity & Session v1 (feature flag, off by default)

- One-time device pairing (`pados device pair`) and server-side HttpOnly sessions for the Local Control Center, so a
  paired browser no longer needs the control token on reload. Since the security closure (A2) the session has less than
  the control-token authority: an allowlist of Control Center routes, with everything else `SESSION_SCOPE_DENIED`. It
  never decides result acceptance (WebAuthn step-up unchanged). The store is owner-only from creation (A3), and there is
  an SSO section in the UI (A4, validated synthetic only).
- OIDC sign-in adapter (Microsoft Entra ID, Google, generic; Authorization Code + PKCE, state, nonce, RS256) with
  PADOS actor and project-role bindings. **NOT_LIVE_VALIDATED** against real tenants.
- Flags, rollback, threat model and tests: `docs/identity/` (`RELEASE_NOTES_IDENTITY_V1.md`, `THREAT_MODEL.md`,
  `SECURITY_TESTS.md`).

### 2026-11-14 release baseline (local-supervised dogfood; production NOT_READY)

- PR #26: the PR #20 to #25 stack lands on `main` as merge commit `1fd5608` (tree identical to the validated RC `202df5c`). Owner-authorized; human code review of the cumulative diff not performed.
- PR #27: result-acceptance step-up guard and other existence probes resolve on the `search_path` (N-1).
- PR #28: vite 7.3.7, source-map-js 1.2.2 (dev toolchain).
- PR #29: `pados init` writes `.env` and the control token owner-only from creation (atomic replace).
- PR #30: certifi 2026.10.23 (critical emSign advisory), Mako 1.4.3.
- PR #31: security register for CodeQL and Dependabot alerts.
- PR #32: pypdf 6.21.4; untrusted PDFs parsed in a bounded isolated worker (P2-11).
- PR #33: OS-enforced isolation for the opt-in model worker (Windows Job Object; Linux RLIMIT_AS and seccomp). Still disabled by default.
- Release baseline, residual register and owner decisions: `docs/releases/PADOS_LOCAL_DOGFOOD_BASELINE_2026-11-14.md`.
- Final engineering report: `docs/releases/PADOS_FINAL_ENGINEERING_REPORT_2026-11.md`.

- Document Intelligence packs (PR #24, stacked on #22). Pinned local embedding (bge-small-en-v1.5) and
  cross-encoder (ms-marco-MiniLM-L-6-v2) engines via the optional `document-intelligence` extra. Governed
  `PASSAGE_RETRIEVAL_DENSE`, `PASSAGE_RANK_FUSION`, `PASSAGE_RERANK_CROSS_ENCODER` and `PASSAGE_EVIDENCE_PACK`
  stages, with templates from PDF or `ocr.document/v1` to evidence, and from evidence to a grounded
  ResultCandidate. Added an operator model-fetch script, a synthetic benchmark (`BENCHMARK_2026-11-14.md`) and
  residuals DI-1 to DI-10.

- Imported governing specification.
- Added P0 application skeleton, governance docs, Docker Compose, scripts, migrations, tests, and validation evidence.

