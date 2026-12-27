# Backup and recovery

For the owner of a PADOS installation. A backup holds the databases, the stored documents (also the kept original files) and evidence, the
settings saved on the settings page, the settings of MCP servers, MCP clients and skills (`PADOS_EXTENSIONS_DIR`), and the project folders
below `PADOS_PRODUCT_WORKSPACE_ROOT` (`--without-projects` leaves them out). It does **not** hold
passwords, tokens, the identity store, model files and their authorization, or project folders that you keep somewhere
else; the command names what it left out.

Of an MCP client the backup holds the SHA-256 of its token, never the token. A client that you revoked after the backup is allowed
again when you restore it: look at `pados mcp client list` and revoke it once more.

## Make a backup

```sh
pados down
pados backup --to /path/on/another/disk/pados-2026-12-23.padosbak --encrypt --recovery-key
pados up
```

Stop PADOS first. The databases and files are read one after the other, so a change in between would leave parts that do
not match, although every checksum is right. The command refuses (`SERVICES_RUNNING`) while the PADOS API answers at its
configured address. It checks this once, at the start, and it cannot see programs that write without the API, such as a
compute node or a second installation: stop those yourself, and start nothing before the backup is done.

PADOS asks for a passphrase twice (12 characters or more; several random words are good) and then shows the recovery key
**once**. Without `--encrypt` the backup is a folder with readable files.

- The passphrase is read from the terminal without showing it. For a scheduled backup use `--passphrase-file FILE` or
  `--passphrase-fd N`; the file is yours to protect. There is no option that takes the passphrase itself, because
  command lines are visible to other programs. PADOS never stores or logs it and never passes it to `pg_dump`.
- The dump goes straight into the encryption. No readable copy is written, also when the backup is interrupted. After an
  error or Ctrl+C the unfinished file is removed. Only when the program is killed or the computer loses power does a file
  that ends in `.partial` stay; it is encrypted, useless and can be deleted.
- `--recovery-key-file` writes a new file that only your account can open, also in a folder that others can read. A disk
  without access rights, such as an exFAT USB drive, protects no file: whoever holds the disk can read the key.
- In a source checkout the command is `python -m pados.install backup … --from-environment`.

## Keep the keys

**Nobody can open an encrypted backup without the passphrase or the recovery key: not PADOS, not its authors.**

1. Put the passphrase in a password manager.
2. Write the recovery key on paper, or print it. Keep it somewhere else than the computer **and** the backup.
3. Do not store either in the folder of the backup, in PADOS, or in a chat.
4. Test both once: `pados backup --verify FILE` and `pados backup --verify FILE --use-recovery-key`.
5. Repeat the test when you change computers, and at least once a year.

Change the passphrase with `pados backup --change-passphrase FILE`. It does not encrypt the content again, the recovery
key stays valid, and older copies keep their old passphrase ([why](BACKUP_FORMAT.md#what-it-does-not-protect-against)).
If you lost the passphrase but have the recovery key, add `--use-recovery-key`. Only one change or move of a file runs at a
time (`BACKUP_BUSY`); for that an empty file `.NAME.lock` appears beside the backup, which may be deleted later.

## Check a backup

`pados backup --verify PATH` reads everything and compares every checksum. The Operations page checks a readable backup in
full; for an encrypted one it can only say that the file looks complete, because it has no key.

**A readable backup is not protected against forgery.** Its checksums find damage. Somebody who can write to the folder can
change a dump and the checksums with it, and a restore runs the SQL in the dump with the rights of your database account.
Restore a readable backup only from a place that nobody else can write to. An encrypted backup cannot be changed without its key, but
whoever made it chose its content: **restore only a backup that you made yourself.** One that somebody else prepared can run code in your PADOS.

## Restore, also on another computer

1. Install PADOS and PostgreSQL there, run `pados init` and `pados doctor`. The PostgreSQL programs must not be older
   than those that made the backup.
2. Copy the backup and run:

   ```sh
   pados restore --from FILE --suffix fromold --files-to /new/empty/folder
   ```

   To use the copy at once, stop PADOS and give `--activate` instead of the two names: `pados restore --from FILE --activate`.
   PADOS then migrates the copy if it is older, starts to use it, and keeps what it used before; `pados restore --switch-back`
   exchanges the two again, and `--switch-back --original` returns to what was used before the first of several restores.
   Only restored databases are migrated. When the backup lacks one, the installation goes on with its own, unchanged; the command
   then says that `pados update --migrate` is needed first.
   Step 4 is done for you, and the command prints a checklist of step 5.
3. The databases are created as `<name>_fromold` and the files go to the new folder. **Nothing that exists is replaced.**
4. The command prints a few lines such as `PADOS_DB_NAME=…`. Put them into `config/pados.env` in place of the lines with the
   same names (in a checkout: `.env`). The restored databases already name the restored files, so keep the folder where it
   is. A project folder that was empty is empty again; project folders that you keep elsewhere are still named at their
   old place, so on the same computer both installations would work in them. Run `pados doctor`, start PADOS, and look at a few projects before you delete anything old. Models have to be
   registered and authorized again on this computer.

5. What does **not** move, on purpose, because it is a permission or a secret of one computer. Do it again on the new one:

   | What | How |
   |---|---|
   | Keys and passwords | Put them into the environment again; the checklist names the variables, never a value |
   | Paired browsers, sign-ins | Pair again: `pados device pair` |
   | Security keys that accept results | Register them again ([Security keys](../identity/ACCEPTANCE_KEYS.md)); a key of the old computer never counts here |
   | The Remote console and its access code | `pados remote init`, then register the key of the other device again |
   | Models | `pados model register`, `pados model authorize` |
   | Devices | On the device `pados node rotate` (the old computer still has the old join code), then here `pados node add`, `pados node authorize` and new approvals |
6. A backup made by an early version (before this release) has no record of where its files lay, so its databases go on naming the old
   places. `--activate` refuses it (`BACKUP_WITHOUT_PLACES`) and changes nothing. Step 2 with `--suffix` and `--files-to` still takes
   everything out. To use it then:

   - on another computer, or when the old files are gone: copy the restored files to the places where they lay before (`artifacts` is
     the folder of `PADOS_ARTIFACT_ROOT`), then do step 4;
   - on the same computer with the old files still there: after step 4 the restored databases and the ones of today name the **same**
     files. Copy those files first, and do not go on working in both.

   Then make a new backup with this version: it records the places.

Restoring is possible only in a terminal. It needs PADOS stopped, it decides which data is current, and the key should not
pass through a browser. Pair browsers and sign in again afterwards: sessions and tokens are not part of a backup.

**What is checked, and when.** The whole backup is checked before anything is created. PostgreSQL then gets only checked
bytes, also when somebody exchanges the backup during the restore: an encrypted backup is read again through the same open
file and with the same key, and each dump of a readable backup is first copied into the new folder and checked there. That
copy needs space for the largest dump and is gone when its database is loaded. A stored file is checked while it is written;
if one is wrong, the new databases and the new folder are removed.

**Readable data during a restore.** The result is readable, as your databases always are. With a PostgreSQL *server* older
than 17 and newer client programs, one temporary SQL script is also unavoidable. It lies in a folder
`pados-restore-…` and is deleted after each database, also after an error. Only your account (on Windows also
administrators) can read that folder; on Windows this needs Python 3.12.4 or newer, and with an older one the folder has the
access rights of your temporary directory. If the
computer loses power in that moment it stays: `pados doctor` names it (`RESTORE_INTERRUPTED`), and
`pados storage cleanup` can remove it after a day, when the folder has the mark that the restore wrote. A folder without it (from an
earlier version, or your own) is only named: look into it, and delete it by hand. Deleting a file does not overwrite the disk; use disk encryption.

## When something is wrong

| Code | Meaning | What to do |
|---|---|---|
| `BACKUP_KEY_REFUSED` | wrong passphrase or recovery key, or the file was changed | try again, check the keyboard layout, use the recovery key |
| `RECOVERY_KEY_MISTYPED` | the check value does not match | compare it with the paper, group by group |
| `BACKUP_HAS_NO_RECOVERY_KEY` | made without `--recovery-key` | only the passphrase opens it |
| `BACKUP_KEY_AREA_DAMAGED`, `BACKUP_DAMAGED_OR_INCOMPLETE`, `BACKUP_CONTENT_MISMATCH` | the file is damaged | use another copy; nothing was restored from this one |
| `BACKUP_KDF_PARAMETERS_REFUSED` | the file asks for more memory than allowed | the file was changed; use another copy |
| `BACKUP_KDF_OUT_OF_MEMORY` | less than the needed memory is free (256 MiB by default) | close programs and try again |
| `SERVICES_RUNNING` | PADOS runs, or something holds its port and does not answer | `pados down`, then try again |
| `BACKUP_BUSY` | another program changes or moves this backup | wait until it is done |
| `DISK_FULL` | no space | free space; `pados doctor` names unfinished files in the backup and cold storage folders; elsewhere, delete `.NAME.*.partial` yourself |

Both the passphrase and the recovery key are lost: the backup cannot be read. If PADOS still runs, make a new backup now.

## Move old backups to cold storage

Set `PADOS_COLD_STORAGE_ROOT` to a folder on another disk. `pados storage move-backup NAME` shows what would move;
`--confirm HASH` copies it, reads the copy back, compares every checksum, makes the copy and its name durable on the disk,
reads the original again, and only then deletes it. It deletes only names that the preview counted, each one directly after a last look
that it is still the same file. Let no other program (a synchronization, for example) write to the backup meanwhile: a file that is
exchanged in the instant between that look and the deletion would be deleted. A cold storage disk whose file system cannot confirm
that the copy lasts gets no backup (`COLD_STORAGE_CANNOT_CONFIRM`), or gets a copy while the original stays. Windows cannot ask this
of a network drive: copy a backup there yourself, check the copy with `pados backup --verify PLACE`, and only then delete the original.

The backup of the last update stays where it is (`BACKUP_OF_THE_WAY_BACK`), because `pados update --rollback --with-backup` needs it
there. It can be moved after the next update.

The copy is private to your account, where the file system of that disk knows rights; FAT and exFAT, common on USB sticks, do
not, and other places can refuse them. The preview finds this out (it makes an empty folder there and removes it) and says before you confirm
that others may be able to read the copy; if the place turns out to be different at the move, nothing is copied (`STORAGE_PLAN_CHANGED`). Use an
encrypted backup there. A disk that cannot keep two names apart that differ only in capital letters refuses such a
backup (`COLD_STORAGE_NAMES_COLLIDE`), and nothing is moved.

**After a new Windows, or on another computer.** On an NTFS disk a readable backup, a folder, belongs to the Windows account that made
it. A new account is another one for Windows, also with the same name, and gets "access denied". Administrators keep their right. So open
the folder in Explorer and choose **Continue**, or run `whoami` in a normal terminal to see the name of your account, and then in a
terminal that you opened as administrator:

```
icacls "E:\cold\NAME" /grant "ACCOUNT:(OI)(CI)F" /T
```

Name the folder of that one backup, never a whole disk. Then check it: `pados backup --verify PLACE`. An encrypted backup is one file,
so there it is `icacls "E:\cold\NAME" /grant "ACCOUNT:F"`. Its passphrase is needed in any case.

`COPIED_ORIGINAL_KEPT` means that both exist, and `reason` says why: `ORIGINAL_CHANGED` (something changed during the move;
compare the two, the copy is what the preview showed), `COLD_STORAGE_NOT_DURABLE`, or `ORIGINAL_NOT_DELETED` (a file is in use
or new; what is left of the original may be incomplete, the copy is complete). Linked folders and junctions are not backups for
PADOS and are never moved.

What was rehearsed: a backup made on Windows was restored on Linux (WSL Ubuntu, a new PostgreSQL cluster) with the
passphrase and with the recovery key, and one made there on Windows. The two were on one physical computer.
