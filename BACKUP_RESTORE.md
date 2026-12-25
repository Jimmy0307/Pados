# BACKUP_RESTORE

A backup set is a directory with a dump of every configured PADOS database (operational, corpus and, if set, proof), a
copy of the stored files and of the settings saved on the settings page, and `backup-manifest.json` with a SHA-256 for each file.

**Without `--encrypt` a set is not encrypted.** It then holds the same private data as the installation: keep it on protected storage. Its checksums find
damage, not forgery, and a restore runs the SQL in the dumps: restore only a set that nobody else could write to. The encrypted
form is one `.padosbak` file. Keys and cold storage: `docs/operations/BACKUP_RESTORE.md`.

## Installed PADOS

```powershell
pados backup --to D:\Backups\pados-2026-12-23
pados backup --verify D:\Backups\pados-2026-12-23
pados restore --from D:\Backups\pados-2026-12-23 --suffix r1 --files-to D:\Restored\pados-files
```

Add `--pg-bin "C:\Program Files\PostgreSQL\18\bin"` when `pg_dump` and `pg_restore` are not on PATH. Their major version
must not be older than the server's. The database account needs CREATEDB to restore, and the `vector` extension must be
installable by it.

Restore never replaces anything. It creates `<database>_<suffix>` and a new directory, and refuses if either exists. To
switch, use `pados restore --activate`; `--switch-back` returns to the state before (`docs/operations/BACKUP_RESTORE.md`). In a checkout,
put the settings that the command prints into the configuration and run `pados doctor`. They are, as far as you use them:

- databases: `PADOS_DB_NAME`, `PADOS_OPERATIONAL_DATABASE_NAME`, `PADOS_CORPUS_DATABASE_NAME`,
  `PADOS_PRODUCT_DATABASE_NAME`;
- files: `PADOS_ARTIFACT_ROOT` (`artifacts`), `PADOS_PRODUCT_OBJECT_ROOT` (`product-objects`),
  `PADOS_PRODUCT_WORKSPACE_ROOT` (`projects`),
  `PADOS_CORPUS_RUNTIME_ARTIFACT_ROOT` (`corpus-objects`, `corpus-operator`), `PADOS_CORPUS_APPROVED_STAGING_ROOT`
  (`corpus-staging`);
- saved settings: `PADOS_SETTINGS_FILE` (`owner-settings/settings.json`), or copy that file to its old place. An older set
  may not have it.

A restore that fails removes what it created; one that is killed can leave the new, incomplete databases behind, and
`pados doctor` names them. The originals are unchanged. A dump is copied into the new directory and checked there before
PostgreSQL gets it, so the restore needs that much more space for a moment.

Stop PADOS first (`pados down`). The backup refuses while the PADOS API answers at its configured address, also in a
checkout; it does not see other programs that write, such as a compute node. Databases and files are read one after the
other, so a change in between could leave parts that do not match.

In the set are also the project folders below `PADOS_PRODUCT_WORKSPACE_ROOT`. If those are large source folders with their
own backup, add `--without-projects`. Not in the set: the configuration file, secrets, and project folders anywhere else.
Links are not followed. The result and the manifest list everything left out.

## Checkout

`.\scripts\backup.ps1` writes a set under `runtime\backups` using the `PADOS_*` environment and records its
path. `.\scripts\restore.ps1 -BackupPath <set>` restores it into new databases. A single `.dump` file from an earlier
version is still restored into `pados_restore_smoke`. In `docker` mode both scripts handle one database: the backup is one
**unencrypted** dump without the stored files and without a manifest, so it is no full backup. Replacing the target needs `-RecreateTarget`.
