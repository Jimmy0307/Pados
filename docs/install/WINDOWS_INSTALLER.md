# PADOS on Windows: the setup program

[繁體中文](WINDOWS_INSTALLER.zh-TW.md)

One file installs PADOS for your own Windows account. You need no administrator rights, and no Node.js, Python or
PostgreSQL. PADOS brings its own copies and does not touch the ones you may have.

You need Windows 10 or 11 (64-bit) and about 1 GB of free space for the program, plus your data and 2 GB in reserve.

## Install

1. Get `PADOS-Setup-<version>-x64.exe` and the SHA-256 value published with it.
2. **Check the file. It is not signed.** Windows shows "Windows protected your PC" (SmartScreen) with an unknown publisher,
   because PADOS has no code-signing certificate yet. That message says nothing about the content; the SHA-256 does. Open
   the Terminal app in the folder of the file and compare:

   ```
   certutil -hashfile PADOS-Setup-<version>-x64.exe SHA256
   ```

   If the value differs, delete the file. If it is the same, start the file and choose **More info**, then **Run anyway**.
3. Follow the setup. It asks for the folder, and whether PADOS starts when you sign in to Windows (off unless you choose it).
   Keep the proposed folder if you can. Outside your user profile the setup accepts only a new folder directly on a disk of
   this computer, for example `D:\PADOS`, and only if no other account can exchange the folders above it.
4. Leave **Start PADOS now** checked.

On a computer that an organization manages, SmartScreen or another rule can forbid unsigned programs. Ask the people who
manage it; do not go around the rule.

**Start the setup program with a double click, not with "Run as administrator".** PADOS needs no administrator rights. If you did
start it as administrator:

- With your own account, PADOS is installed for that account, as usual, and later normal starts can use the same data. But the
  PADOS that the setup starts at its end keeps administrator rights until it is stopped, and a normal program may not stop it.
  It also reads no files and starts no MCP servers then: every import ends with `KNOWLEDGE_RUNS_AS_ADMINISTRATOR`. Restart Windows,
  then start PADOS from the Start menu.
- If Windows asked for the name and password of **another** account, PADOS was installed for that other account, and your Start menu
  does not show it. Uninstall it there, and run the setup with a double click.
- `FOLDER_OF_ADMINISTRATORS`: folders of an older version can be opened by administrators only.
  To repair this, start PADOS once as administrator: right-click PADOS in the Start menu and choose “Run as administrator”, or run “pados up” in a terminal that you opened as administrator. Then restart Windows and start PADOS normally.
  That start gives your account its right on the folders; the setup program alone does not.

## First start

A page opens in your browser and shows what happens. The first start takes one or two minutes: PADOS makes its private
database, its passwords and its settings. Then the page changes to PADOS, and this browser is already connected (paired).
There is no code to copy.

PADOS makes its data folder itself. If the folder exists already and has files of something else, PADOS changes nothing and says
`HOME_NOT_EMPTY`.

The connection link works once and only for five minutes. For another browser on this computer, choose **PADOS** in the Start
menu while that browser is your default browser, or open the **PADOS terminal** and run `pados device pair`.

## Every day

| Start menu | What it does |
|---|---|
| PADOS | starts PADOS if necessary and opens it |
| PADOS status | says whether it runs, its address, version and data folder |
| Stop PADOS | stops PADOS and its database. During an update, a backup or a command in a terminal it waits a moment and then refuses |
| Set up AI | turns on AI step by step with numbered choices: a model of this computer, or a cloud model if you want one ([more](USER_INSTALLATION_GUIDE.md)) |
| PADOS terminal | a window where the `pados` commands work, for example `pados doctor` |
| Uninstall PADOS | see below |

PADOS keeps running when you close the browser. It is reachable only from this computer.

## A new version

1. Start the new setup program. It stops PADOS, replaces the program and keeps your data.
2. Choose **PADOS** in the Start menu. If the new version changes the format of your data, PADOS asks first. It then makes a
   backup, reads it again to check it, changes the data and starts once as a test.
3. If the migration or the test start fails, PADOS puts your data back from that backup and goes on with the version you had.
   The page shows the code. This also holds when the update is killed or the power fails: the next start of PADOS first puts the
   data back. Should that fail (`UPDATE_NOT_UNDONE`, for example with a full disk), PADOS does not start, keeps the backup and
   tries again at the next start.

To go back later, stop PADOS and run one of these in the PADOS terminal:

```
pados update --rollback
pados update --rollback --with-backup
```

The second one is for an update that changed your data: it also takes the databases back to the backup of that update. What
you added since is kept in databases with another name, but PADOS no longer shows it. The backups of updates are in
`%LOCALAPPDATA%\PADOS\backups`. PADOS does not delete them; delete old ones yourself when you need the space.

## Backup and restore

Stop PADOS, then in the PADOS terminal:

```
pados backup --to D:\Backups\pados-2026-12-24 --encrypt
pados restore --from D:\Backups\pados-2026-12-24 --activate
pados restore --switch-back
```

`restore --activate` puts the backup into new databases and a new folder, then uses those. Nothing you have now is deleted, and
`--switch-back` returns to it. After several restores, `--switch-back --original` returns to what you used before the first one. If
that data has the format of an older version, PADOS asks at the next start before it converts it, and makes a backup first.
**Restore only a backup that you made yourself.** A restore runs what the backup contains, so a backup that somebody else prepared can run code in your PADOS. More: [Backup and restore](../operations/BACKUP_RESTORE.md).

## Keys and passwords

The password of the private database, the control token and the keys that you store are in the Windows Credential Manager
(Control Panel, Credential Manager, Windows Credentials), under names that begin with `PADOS/`. They are encrypted for your
account. A program that runs under your account can read them, as with every program that uses this store.

```
pados provider-key set OPENAI_API_KEY --for https://api.openai.com    asks for the key twice; it is not shown
pados provider-key list                                               names, addresses and times only
pados provider-key delete OPENAI_API_KEY
pados secret rotate database                                          a new password for the private database
pados secret rotate control-token                                     a new control token
```

A key goes only to the address you saved it for. An environment variable with the same name still comes first. The keys belong to this
installation: they go when you uninstall PADOS and choose to delete the data, and stay when you keep the data. More:
[OS_KEY_STORE.md](../security/OS_KEY_STORE.md).

## Approve results with this computer's Windows Hello

Accepting a result needs a security key: Windows Hello, a passkey or a USB key. Register it on the page **This browser & devices**. The
page shows a check code. For the first key, open the PADOS terminal, run `pados key confirm` and type that code. A web page alone can
never give the first key; that is on purpose. Later keys are approved with a key you have. `pados key list`, `pados key revoke` and
`pados key reset` manage the keys. More: [ACCEPTANCE_KEYS.md](../identity/ACCEPTANCE_KEYS.md).

PADOS opens at `http://localhost:<port>`, because browsers give no key to an address that is a number. If another program uses that name
on the port, PADOS opens at `http://127.0.0.1:<port>`: everything works there, except keys.

## Let PADOS ask a language server

PADOS can find where a name is defined and used, and list the problems of source files, with Pyright, basedpyright or TypeScript 7. It
brings none of them. Install one yourself (Pyright and basedpyright also need Node.js), then open the PADOS terminal:

```
pados language-server allow pyright      copies the installed server, tests the copy in the sandbox and asks you to confirm
pados language-server list               what you allowed, with version and SHA-256
pados language-server remove pyright
```

More: [LANGUAGE_SERVERS.md](../packs/language_servers/LANGUAGE_SERVERS.md).

## Uninstall

Use **Uninstall PADOS**, or the list of installed apps in Windows. Your data stays in `%LOCALAPPDATA%\PADOS`, and a later
installation uses it again. The uninstaller deletes your data only if you check the box for it and confirm a second question.
It then deletes what PADOS itself makes in the data folder, including the backups of updates and the records of the development factory, of the checks of projects and of language servers, and the keys and passwords that this installation saved in Windows. Your own files in that folder stay,
and so do backups in other folders and the folder `models`: local AI models, also the one for search by meaning. To remove that
one, run `pados model embedding remove` before you uninstall, or delete the folder afterwards.

Before anything is removed, the uninstaller stops PADOS and looks whether another program uses a file of PADOS, first in the program, then
in the data (if it is to be deleted). It waits up to 30 seconds each time, and then it stops, says so, and has deleted nothing: the program and the data are complete.

The uninstaller keeps the data and says so, even if you checked the box, when another PADOS installation of your account uses the
same data, when PADOS did not make the data folder itself (for example an earlier npm installation), or when the program is damaged.

## Damaged program files

Every start first compares all program files with the list that the build made (size and SHA-256; this takes about a second). When a
file is missing or was changed, for example by a full disk, a disk error or a virus scanner, nothing starts. PADOS names the file and
says what to do. The reason is also in `pados-start.log` in the program folder.

- **Stop:** `Stop PADOS` and `pados down` also stop a damaged PADOS that is still running, and tell you which file is damaged.
- **Repair:** run the setup program again. It stops PADOS, copies all files, checks every one, and only then replaces the program. Your data is
  not touched. You can also uninstall a damaged installation directly.
- PADOS runs from a copy of the program in its data folder. If a file of that copy is damaged, the next command replaces the copy. The
  damaged one stays beside it, below `runtime`, with a name that contains `.replaced-`. PADOS does not use it and does not delete it by itself; `pados doctor` names it.
  **You may delete it by hand.**
- "Another program has files of PADOS open" (`RUNTIME_IN_USE`): a virus scanner or another program read the new files for longer than 30
  seconds. Your data is not affected. Choose PADOS in the Start menu again. If it stays, restart the computer, then look whether your
  account may change the data folder.
- If the damaged file is `PADOS.exe` or `pados-run.exe` itself, Windows cannot start the check and shows a message of its own. The
  repair is the same.
- **You replaced a library on purpose** (the licenses of psycopg, libintl and libiconv allow it): the check refuses it until you
  accept the file. In a terminal: `"<program folder>\package\runtime\python\python.exe" -I -B -m pados.install.program_files "<file>"`

## Folders

A folder name can have letters of any language on a disk with short names; drive C: usually has them. Where the database could not read the
name, the setup says so before it changes anything. Then choose a name in English letters.

Names with blanks and Chinese characters work. Windows limits the length of a path to 259 characters. PADOS adds up to about 140 of
them itself, so the program folder and the data folder may have only a little more than 100 each. The setup says the exact limit and
refuses a longer path before it copies anything.

## The portable ZIP

`PADOS-<version>-windows-x64.zip` holds the same files. Unpack it into a folder of your user profile (other
accounts of the computer can often change files elsewhere) and start `PADOS.exe`. Stop with
`Stop PADOS.cmd`. To repair damaged files, unpack the ZIP into a new folder. It makes no entry in the Start menu or the list of programs. Your data is also in `%LOCALAPPDATA%\PADOS`, so
do not run it next to an installed PADOS.

**To carry your data with the program**, make a folder with the name `PADOS-Data` beside `PADOS.exe` before the first start. PADOS then
keeps everything there: database, projects, settings. Without this folder nothing changes: the data is in `%LOCALAPPDATA%\PADOS`. If the
variable `PADOS_HOME` is set, the folder that it names comes first.
To move it, choose "Stop PADOS" first, wait until it has stopped, and then copy the whole folder. At the next start PADOS notes the new
place, also another drive letter, in its settings and databases, and closes the data to other accounts. What to know:

- **Use only your own `PADOS-Data`. It is as trusted as a program:** its database can run code in your account. PADOS cannot tell whether
  somebody prepared it, and does not check the database. **A Yes to the folder of somebody else can cost you your Windows account.**
  So `PADOS.exe` asks once at each new place whether the data is yours, and names the folder. No is the default.
  Before a Yes nothing in the folder is changed or started, and "Stop PADOS", `pados` and every other command refuse it with
  `DATA_FROM_ANOTHER_PLACE`. When you carry the folder back, PADOS asks again.
- After the Yes PADOS goes on with your projects, documents, database, backups, downloaded models and settings that are plain values, such as
  numbers and model names. **Everything else is put aside** into `PADOS-Data\before-<time>`: program copies, logs, every setting that is a path,
  a program or an address, and the entries for model servers, MCP servers, skills, language servers, project checks, other computers, the
  Remote console, paired browsers and security keys. The start page names what you have to enter again. PADOS never reads the folder
  `before-<time>`; look your earlier values up there, and delete it when you need it no longer.
- Links inside a project, such as those that pnpm makes in `node_modules`, are put aside as well, and what they lead to is not touched. The start
  page names the projects: install their packages again. A link anywhere else in `PADOS-Data` is refused with `DATA_FOLDER_IS_A_LINK`, and the
  message names it.
- After `pados restore --activate`, the way back (`--switch-back`) ends with the move, and the start page says so. If you want to go back,
  do it before you copy the folder. The earlier data itself stays in the folder.
- Who once had a copy of your folder can bring it back to the same place on your computer later, and PADOS does not ask. Keep the disk with you.
- Passwords and keys stay in Windows, for the earlier place on the earlier computer. PADOS makes its own again and says so on the start page.
  Enter the keys of model services again, and pair the browser again.
- The entries of every earlier place stay in Windows there. `delete-data` before you leave a place removes them together with the data. Later,
  open "Credential Manager" in Windows, choose "Windows Credentials" and remove the entries that begin with `PADOS/`. If PADOS is also
  installed there, remove only those that `delete-data` names (`earlier_places`, with `--json`).
- **To another computer:** copy the folder to a disk, and copy it from the disk to a folder of the other computer. Do not start it on the
  disk in between: PADOS closes its data to every other account, and the other computer could not open it (`DATA_OF_ANOTHER_ACCOUNT`).
- Use it at one place at a time. A copy is a second PADOS: what you do in one does not reach the other.
- Keep the path short: `PADOS-Data` with its whole path may have 97 characters, or the start ends with `HOME_PATH_TOO_LONG`.
- The disk needs NTFS. A network folder, and a disk with FAT or exFAT (many USB sticks), are refused with
  `DATA_ON_NETWORK_FOLDER` or `DATA_DISK_WITHOUT_RIGHTS`.
- The folder is not encrypted. Who finds the disk can read your data. Encrypt the disk, for example with BitLocker.
- An update that was interrupted must be finished where it ran (`DATA_WITH_UNFINISHED_UPDATE`): put the folder back and start PADOS there once.
- For a new version, unpack the new ZIP into a new folder and move `PADOS-Data` there. The old version does not come with it, so keep the
  old folder with a copy of the data until the new one works. If you say No to the conversion of the data (`DATA_OF_OLDER_VERSION`), or the
  update does not work, move `PADOS-Data` back into the old folder and start the old version. To use data that you have already, stop PADOS and
  move the content of `%LOCALAPPDATA%\PADOS` into `PADOS-Data`.
- Before you throw the folder away: `"<folder>\pados-run.exe" delete-data --yes` deletes the data and its keys in Windows.
- Neither the setup program nor an uninstaller deletes `PADOS-Data`. Only `delete-data` and you do.

## Without questions

```
PADOS-Setup-<version>-x64.exe /S [/AUTOSTART=yes] [/HOME=data folder] [/D=program folder]
"<program folder>\uninstall.exe" /S [/DELETEDATA=yes]
```

`/D` must be last and takes no quotation marks. The setup returns 0 when it is done and 2 when it refused; then the version you
had is still there. The uninstaller returns 2, too, when a part of the program could not be deleted: close the program that uses it and
run it again. 2 also stands for a second setup on the same folder, a file that did not arrive
correctly, not enough free space (the setup looks before it changes anything, and names how much it needs), and a new file that another program kept open for longer than 30 seconds (wait a minute, then run it again). The unfinished copy
then stays in a folder `new-<8 characters>` in the program folder (up to about 320 MB). The same
setup uses it again, or takes a folder with another number when a program still uses it. What an interrupted deletion left of an earlier version is in `node.old`, `cli.old`, `package.old`, `postgres.old`
or `old-<8 characters>`. PADOS never uses these folders, and neither the setup nor the uninstaller deletes them; both name them with
their size at the end and in the log. **You may delete them by hand, but not while a file `setup.pending` is in the program folder:** then they are the version
before; start PADOS first, which puts them back. Neither program
shows a window with `/S`; the reason of a refusal is at the end of `%TEMP%\PADOS-setup.log`. The uninstaller returns 3 when it removed the program but kept data that it was told to delete, also when
only files stay in the data folder that PADOS did not make, or models; the message names them.
When 2 and 3 are both true, it returns 2, and the log also says that the data was kept. With `/DELETEDATA=yes` the data goes first. If a
file of the program then stays, the message says that the data has already been deleted, and the second run needs no such option. If only a
part of the data could be deleted, the program stays, the answer is 2, and the message names the data folder: run it again with the option.
If the data folder cannot be reached (its disk or network share is missing), nothing of it is deleted: the program goes, the answer is 3,
and the log says where the data was. If only the folder is missing, for example because you renamed it, nothing is deleted either and the answer is 3. The log then
says how to remove the passwords and keys that PADOS saved in Windows for this folder. If PADOS was never started, there is neither a folder nor a
key: the answer is 0.

`PADOS.exe` and `pados-run.exe` pass on the exit code of the command, or return 40 (a file is damaged), 41 (a program could not run or
crashed), 42 (no answer in time; its processes were ended), 43 (a setup works on this folder, or `setup.switch` in it is held by another program; the message says which), 44 (path too long), 45 (wrong use), 49 (only for the setup: PostgreSQL cannot read the name of the folder) or
48 (PADOS is damaged and could not be stopped completely; the message names what still runs). While an update, a backup or a restore is at
work, a damaged PADOS is not stopped: the exit code is 4, or 1 for `pados down`.
`PADOS.exe` with `--quiet` shows no window; `pados-run.exe` never shows one.

Use a disk with NTFS, as Windows itself does. On FAT32 or exFAT an upgrade that loses power can leave PADOS without its start program;
run the setup again to repair it.

If something does not work: [Troubleshooting](TROUBLESHOOTING.md).
