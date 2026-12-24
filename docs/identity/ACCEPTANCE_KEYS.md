# Security keys: accept a result on this computer

A verified result counts only after a person accepts it with a key: Windows Hello (face, fingerprint or PIN), a passkey or
a USB security key. This page says how to register a key, how it works and what it does not protect against.

## Register a key and accept a result

1. Open the Control Center at `http://localhost:8088/ui/operator.html` (`pados up` prints the address with your port).
2. Pair the browser once: `pados device pair`, then type the code on **This browser & devices**.
3. On the same page, under **Security keys**, choose **Register a key**. The browser asks for Windows Hello or your key.
4. **The first key:** the page shows one command and a check code, once. Run the command in a terminal of this computer and
   type the code:

   ```sh
   pados key confirm key_0123456789abcdef
   ```

   **Every later key:** choose **Approve with a key I have** on the page. The terminal refuses it (`KEY_NEEDS_ACTIVE_KEY`).

5. Open **Waiting for me**, look at the result, then choose **Accept with my key** or **Reject with my key**.

A new key waits 10 minutes for step 4. After that, or when you loaded the page again before step 4, register it again: only the
page that made a key has its code. If the page shows a waiting key that you did not make, discard it, revoke the paired
browsers and pair again.

| You want to | Where |
| --- | --- |
| See the keys | **This browser & devices** → **Security keys**, or `pados key list` |
| Rename or revoke a ready key | The same place: one of your ready keys is asked. Without a key at hand: `pados key revoke KEY_ID` |
| Discard a waiting key, also one of the Remote console | The same place, no key needed |
| Replace a key that still works | Register the new one, approve it with the old one, then revoke the old one |
| Approve a key of the Remote console | **Security keys** on this computer: type the code that the other device shows |
| Revoke the last key | `pados key revoke KEY_ID` in a terminal; the browser refuses it |
| Start again after all keys were lost | `pados key reset` in a terminal: it revokes every key, also those that were written into `remote.json`. Then register a first key |
| Start again after `KEY_REGISTRY_TAMPERED` | Find the cause first, then `pados key reset` |

**`KEY_NEEDS_ACTIVE_KEY`** means: a key counts already, so the terminal gives no other one, but you cannot use the one that
counts (it is lost, or it belongs only to the Remote console under another host name). The way out: `pados key list`, then
`pados key revoke KEY_ID` for every key that is `ACTIVE`, or `pados key reset` for all at once. After that `pados key confirm`
gives a first key again. A key that waited in the meantime may be over: register it again.

A revoked key never counts again. The same device can be registered as a new key. `pados key reset` keeps the list of
revoked keys, unless the file was damaged or deleted: then that list is lost. Keys in `remote.json` (`presence_credentials`) are put on
the list again each time. When that file cannot be read, whatever is wrong with it, the command revokes the other keys and says that those in it are not revoked, with the kind of the error and whether the Remote console can start with such a file. A key that somebody
writes into `remote.json` later counts.

## What it protects against, and what not

It protects against web pages, against a stolen browser session, and against programs that only have the control token.

**It does not protect against a program that already runs under your own account.** Such a program can open a console and type
there, read the sealing key, write the key file, or change PADOS itself. It cannot sign with a key that counts. Therefore the
terminal gives only the first key, and the way to start again (`pados key reset`) first takes every key away and is recorded:
you notice it, because your own key stops working. A program that writes the files itself leaves no such trace.

A stolen session cookie remains useful until it ends: see [the threat model](THREAT_MODEL.md#security-keys-2026-12-24).

## Why the page must be opened as localhost

Browsers give no key to a page whose address is a number. `http://127.0.0.1:<port>` keeps working for everything else and
shows a link to `http://localhost:<port>`. A pairing belongs to one address, so pair again after you follow the link.

Both ways to start the Control Center (`pados up` and `pados serve` from a checkout) listen on `127.0.0.1` and on `[::1]`,
because a browser asks `[::1]` first for `localhost`. A server that was started in another way, for example with `uvicorn`
directly, does not listen there and refuses keys. If another program already holds `[::1]` on that port, keys are refused (`LOCALHOST_NAME_NOT_OURS`) and everything else works. This is decided at
the start and stays so until the next start, because a page of that program may still be open. `pados up` and `pados status`
then print the number address. `pados remote serve` does not start at all in that case (`REMOTE_LOCALHOST_NAME_TAKEN`).
Neither address can be reached from another computer.

## How it works

- **Registry.** `acceptance-keys.json` in the identity store directory holds public keys only. The file is owner-only and
  sealed with an HMAC under `server.key`. An edited, damaged, deleted or readable file gives no keys at all.
- **States.** `PENDING` (made by a browser, counts for nothing) → `ACTIVE` (the first by the terminal, others by an active key) → `REVOKED` (final).
- **Check code.** 40 bits of a hash over the key id, owner, host name, credential id and public key. Only the
  answer to the registration has it; the page keeps it in memory, and no list repeats it. At most 5 keys wait for each paired
  browser and for each person of the Remote console, so neither can block the other. None replaces another one, and the page and the terminal say when more than one waits.
- **First key.** `pados key confirm` needs an interactive terminal and refuses as soon as one key is active.
- **Later keys, and changes of a ready key.** An active key of this computer signs a challenge that commits to the act
  (approve, rename, revoke), the new name and the whole record of the key. It belongs
  to one session, is used up by the first attempt and ends after 120 seconds. User verification, origin, host name and
  counter are checked as for a decision, and the registry is read again before the change. To approve, the code of the new
  key is needed too.
- **Decision.** The unchanged path of the Remote console: a challenge that commits to the candidate digest, project,
  ScopeVersion, action and session; one assertion with user verification; a single-use proof; then the CAS. The page sends
  the digest that it showed; another one is refused (`RESULT_CHANGED`).
- **One registry.** The Remote console on `localhost` uses the same keys. A console under another host name needs a key
  registered there, because a key belongs to a host name. It waits for the same confirmation, or for the approval on this computer.
- **Audit.** Registered, confirmed, renamed and revoked keys, step-ups and refusals are in the identity audit. A decision on
  this computer names its action and candidate (`owner/APPROVE/candidate:…`), and `RESULT_DECIDED` says how it ended: when two
  people decide at once, one is `SUCCEEDED` and the other `REFUSED`. `OUTCOME_UNKNOWN` means that something failed in that
  moment, for example the database: look at the result itself. Decisions in the Remote console are only in its own ledger so far. Registering,
  renaming, confirming and deciding are refused when the audit cannot be written; revoking is not.

## Routes

All need a paired browser session, its CSRF value for changes, and an allowed origin. The control token is refused.

| Route | Does |
| --- | --- |
| `GET /identity/v1/keys` | List the keys and say whether this address can use one |
| `POST /identity/v1/keys/registration-options`, `POST /identity/v1/keys` | Register; the key is `PENDING` |
| `POST /identity/v1/keys/{key_id}/approval/challenge`, `/approval` | Let a waiting key count, with an assertion of an active one |
| `POST /identity/v1/keys/{key_id}/change/challenge`, `/change` | Rename or revoke an active key, with an assertion of an active one; never the last |
| `POST /identity/v1/keys/{key_id}/rename`, `/discard` | Rename or drop a key that waits |
| `POST /identity/v1/results/{candidate_id}/challenge`, `/decision` | Accept or reject one result |

## Changes in the approval core

The rules for a decision did not change. These lines of `src/pados/remote` did:

| File | Change | Effect |
| --- | --- | --- |
| `step_up.py` `consume` | Takes the keys that count now; a proof of another key is refused | Stricter |
| `service.py` `_decide` | Passes the actor's current keys to `consume` | Stricter |
| `app.py` | The actors get the keys of the registry (`ActorsWithKeys`) besides those in the configuration | **Wider:** a key registered in PADOS counts for the remote actor with the same id and the same host name. Keys of `localhost` count so only in the listener, not in the Control Center's own process. Needed, because otherwise a person would write every public key into the file by hand. Narrower too: a revoked key no longer counts, also when it stands in the file |
| `presence.py` | The enrolment answer says whether a passkey may be copied (`backup_eligible`) | Shown only |
| `routes.py` | The enrolment stores the key as waiting; it counts for nothing | Adds a waiting key |
| `config.py` | Optional `port` | The listener's port |
| `serve.py` | Holds both loopback addresses for `localhost`; refuses plain http on a private address behind https | Stricter |

## Limits

- If somebody deletes the key file **and** the marker beside it (`.acceptance-keys.made`), PADOS cannot tell this from a new
  installation: the list of revoked keys is lost. It takes write access to the identity store. No key counts afterwards.
- Behind a TLS proxy, the console on a private address trusts the header `X-Forwarded-Proto`. Any program can write it. The
  check only keeps a person's browser from using plain http; it does not authenticate the proxy.
- Attestation is not checked, so PADOS cannot tell a physical key from a software one.
- A key device shows no text of PADOS. What you accept is what the page shows; the signature covers its digest.
- Backups leave the identity store out. After a restore on another computer, register a key again.
- One browser or person can open 32 decision sessions in 8 hours (`REMOTE_SESSION_LIMIT_REACHED`); the owner shares this
  number with the Remote console.
- **NOT_LIVE_VALIDATED:** real Windows Hello and physical keys. The tests use Chromium's software authenticator. The script
  for the real test is in [EXTERNAL_ACCEPTANCE_RUNBOOK.md](../operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md).

The threats and their answers are in [THREAT_MODEL.md](THREAT_MODEL.md#security-keys-2026-12-24).
