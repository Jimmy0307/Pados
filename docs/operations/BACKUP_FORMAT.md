# Encrypted backup format `pados.encrypted-backup.v1`

Code: `src/pados/install/backup_crypto.py` (container), `src/pados/install/backup_archive.py` (content). How to use it:
[`BACKUP_RESTORE.md`](BACKUP_RESTORE.md). Tests: `tests/install/test_backup_crypto.py`,
`tests/integration/test_backup_restore_postgres.py`.

## Layout

All integers are big endian.

| Part | Size | Content |
|---|---|---|
| Magic | 8 bytes | `PADOSBK1` |
| Header length | 4 bytes | at most 4096 |
| Header | as above | canonical JSON: `format`, `cipher`, `chunk_bytes`, `key_area_bytes`, `salt` (32 random bytes) |
| Key area A, key area B | 8192 bytes each | the same canonical JSON twice, padded with zero bytes |
| Chunks | 1 MiB + 16 bytes each, the last one shorter | AES-256-GCM |

A **key area** has a `generation`, one or two `slots`, and a `seal`. A slot holds the data key (32 random bytes, new for
every backup) wrapped with AES-256-GCM:

- `passphrase`: the wrapping key is Argon2id over the passphrase (Unicode NFC) with a 16-byte salt. Default cost: 256 MiB,
  3 iterations, 4 lanes. The file states the cost; PADOS refuses a file outside 19 MiB to 1 GiB, 1 to 10 iterations and
  1 to 16 lanes before it spends anything, so a changed file cannot exhaust the computer.
- `recovery`: the wrapping key is HKDF-SHA-256 over a random 256-bit key. The key is shown as groups of four characters
  with a check value, so a typing mistake is told apart from a wrong key.

Each slot is bound to the header and to its own parameters. The seal, under a key derived from the data key, covers the
whole area: a slot cannot be added, removed or changed without the key.

**Chunks** follow the STREAM construction. The key is HKDF-SHA-256 of the data key with the hash of the header as salt.
The nonce is `000000 | chunk number (8 bytes) | last flag (1 byte)`; the associated data is the header hash and the nonce.

| Change to the file | Why it is found |
|---|---|
| A byte of a chunk | the tag of that chunk |
| Chunks swapped, repeated or dropped | the number is part of nonce and associated data |
| The file ends early, or data is added | only the last chunk has the last flag |
| A chunk from another backup | another key and another header hash |
| Magic, header or cost parameters | they are bound into slots, seal and chunks |
| One key area damaged | the other is used; `pados backup --verify` reports it, and a passphrase change repairs it |

**Content** (all of it encrypted) is a list of entries, `name length | name | (block length | block)... | 0`: the database
dumps, the stored files and, last, the manifest with every size and SHA-256. A backup without a manifest was never finished.
Names are UTF-8; a Linux name that is not UTF-8 keeps its bytes. Windows refuses to restore a name with `:` or `\`
(`BACKUP_NAME_NOT_ALLOWED_ON_WINDOWS`).

## What is visible without a key

The magic value, the format, the sizes above, the salts, the Argon2id cost, whether a recovery key exists, how often the
passphrase was changed (`generation`), and the size of the file. **Not** visible: database names, project and file names,
number and sizes of the files, the PADOS version and the date. The file's own name and date are what the file system shows.

## What it does not protect against

- Somebody who controls the computer while a backup is made or restored.
- An older copy of the file: a passphrase change replaces the wrapping, not the data key. Somebody who has an older copy
  **and** the older passphrase can still read that copy. If a passphrase is known to others, make a new backup and
  delete the old files.
- Deletion, or replacing the file with an older valid backup. Keep more than one copy and note the dates.

## Changing the format

A reader accepts exactly this version (`BACKUP_FORMAT_NOT_SUPPORTED` otherwise). A change of any rule above needs a new
`format` value; reading v1 must then stay possible.
