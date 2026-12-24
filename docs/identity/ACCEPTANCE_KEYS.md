# Security keys: accept a result on this computer

A verified result counts only after a person accepts it with a key: Windows Hello (face, fingerprint or PIN), a passkey or
a USB security key. This page says how to register a key, how it works and what it does not protect against.

## Register a key and accept a result

1. Open the Control Center at `http://localhost:8088/ui/operator.html` (`pados up` prints the address with your port).
2. Pair the browser once: `pados device pair`, then type the code on **This browser & devices**.
3. On the same page, under **Security keys**, choose **Register a key**. The browser asks for Windows Hello or your key.
4. The page shows one command and a check code. Run the command in a terminal of this computer and type the code:

   ```sh
   pados key confirm key_0123456789abcdef
   ```

5. Open **Waiting for me**, look at the result, then choose **Accept with my key** or **Reject with my key**.

A new key waits 10 minutes for step 4. After that, register it again.

| You want to | Where |
| --- | --- |
| See, rename or revoke keys | **This browser & devices** → **Security keys**, or `pados key list` |
| Replace the only key | Register and confirm the new one first, then revoke the old one |
| Revoke the last key (lost or stolen) | `pados key revoke KEY_ID` in a terminal; the browser refuses it |
| Start again after `KEY_REGISTRY_TAMPERED` | `pados key reset`; read the cause first |

A revoked key never counts again. The same device can be registered as a new key. After `pados key reset` nothing is remembered, also not what was revoked.

## Why the page must be opened as localhost

Browsers give no key to a page whose address is a number. `http://127.0.0.1:<port>` keeps working for everything else and
shows a link to `http://localhost:<port>`. A pairing belongs to one address, so pair again after you follow the link.

`pados serve` listens on `127.0.0.1` and on `[::1]`, because a browser asks `[::1]` first for `localhost`. If another program
already holds `[::1]` on that port, keys are refused (`LOCALHOST_NAME_NOT_OURS`) and everything else works. Neither address
can be reached from another computer.

## How it works

- **Registry.** `acceptance-keys.json` in the identity store directory holds public keys only. The file is owner-only and
  sealed with an HMAC under `server.key`. An edited, damaged or readable file gives no keys at all.
- **States.** `PENDING` (made by a browser, counts for nothing) → `ACTIVE` (after the terminal) → `REVOKED` (final).
- **Check code.** 40 bits of a hash over the key id, owner, host name, credential id and public key. Only the browser that
  made the key sees it. `pados key confirm` needs an interactive terminal, and no route of the API can do the same.
- **Decision.** The unchanged path of the Remote console: a challenge that commits to the candidate digest, project,
  ScopeVersion, action and session; one assertion with user verification; a single-use proof; then the CAS. The page sends
  the digest that it showed; another one is refused (`RESULT_CHANGED`).
- **One registry.** The Remote console on `localhost` uses the same keys. A console under another host name needs a key
  registered there, because a key belongs to a host name. It waits for the same `pados key confirm`.
- **Audit.** Registered, confirmed, renamed and revoked keys, step-ups and refusals are in the identity audit. Registering,
  renaming, confirming and deciding are refused when the audit cannot be written; revoking is not.

## Routes

All need a paired browser session, its CSRF value for changes, and an allowed origin. The control token is refused.

| Route | Does |
| --- | --- |
| `GET /identity/v1/keys` | List the keys and say whether this address can use one |
| `POST /identity/v1/keys/registration-options`, `POST /identity/v1/keys` | Register; the key is `PENDING` |
| `POST /identity/v1/keys/{key_id}/rename`, `/revoke` | Rename; revoke, except the last active key |
| `POST /identity/v1/results/{candidate_id}/challenge`, `/decision` | Accept or reject one result |

## Limits

- Attestation is not checked, so PADOS cannot tell a physical key from a software one.
- A key device shows no text of PADOS. What you accept is what the page shows; the signature covers its digest.
- Backups leave the identity store out. After a restore on another computer, register a key again.
- One browser or person can open 32 decision sessions in 8 hours (`REMOTE_SESSION_LIMIT_REACHED`); the owner shares this
  number with the Remote console.
- **NOT_LIVE_VALIDATED:** real Windows Hello and physical keys. The tests use Chromium's software authenticator. The script
  for the real test is in [EXTERNAL_ACCEPTANCE_RUNBOOK.md](../operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md).

The threats and their answers are in [THREAT_MODEL.md](THREAT_MODEL.md#security-keys-2026-12-24).
