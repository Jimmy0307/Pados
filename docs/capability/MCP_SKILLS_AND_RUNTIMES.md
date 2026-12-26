# MCP, skills and external runtimes

Four optional things, all off until a person turns them on at a terminal of the PADOS computer. The Control Center page
**Extensions** (擴充功能) shows their state and the commands.

| What | Direction | Command |
| --- | --- | --- |
| MCP clients | Claude Code, Codex or an IDE asks PADOS | `pados mcp serve`, `pados mcp client add, list, revoke` |
| MCP servers | PADOS calls one tool of a server in an approved step | `pados mcp server`, `pados mcp tool`, `pados mcp step` |
| Skills | A plan chooses reviewed instructions | `pados skill add, list, show, enable, disable, remove` |
| External runtimes | REA inspects a file, OpenMAIC runs a learning session | `pados external ...` |

Commands that give access (`client add`, `server add`, `tool approve`, `server enable`, `skill enable`,
`external set-*`, `external enable`, `external inspect`, `external learn`) need a person who types a word at a real terminal. A script or an agent with piped input is refused.

In a source checkout, write `python -m pados.cli.main` instead of `pados`.

## 1. Let Claude Code or Codex ask PADOS

1. Allow the program. It gets a token for the named projects only; the token is stored as a digest and shown once.

   ```
   pados mcp client add claude-code --project PROJECT_ID --token-file C:\Users\me\pados-claude.token
   ```

   Without more options the client reads projects whose data level is `PUBLIC`. **A cloud client passes on what it reads.**
   `--max-classification INTERNAL` (or `CONFIDENTIAL`) allows more; `RESTRICTED` never leaves. `--allow-drafts` lets it
   submit task drafts. The token ends after 90 days (`--days`, at most 366).

2. Tell the program how to start PADOS. The client starts it; you do not.

   Claude Code, installed PADOS on Windows (`pados` is a `.cmd` file there), then on Linux:

   ```
   claude mcp add pados --scope user -- cmd /c pados mcp serve --token-file C:\Users\me\pados-claude.token
   claude mcp add pados --scope user -- pados mcp serve --token-file /home/me/pados-claude.token
   ```

   Claude Code, source checkout. `--config` is required: the client chooses the folder PADOS is started in, and a `.env` that
   happens to lie there must not decide which database is opened.

   ```
   claude mcp add pados --scope user -- C:\PADOS\.venv\Scripts\python.exe -m pados.cli.main mcp serve --config C:\PADOS\.env --token-file C:\Users\me\pados-claude.token
   ```

   Codex, in `~/.codex/config.toml`:

   ```toml
   [mcp_servers.pados]
   command = 'C:\PADOS\.venv\Scripts\python.exe'
   args = ["-m", "pados.cli.main", "mcp", "serve", "--config", 'C:\PADOS\.env', "--token-file", 'C:\Users\me\pados-codex.token']
   ```

   Another client: the same program and arguments, transport `stdio`. The token may also come from the environment variable
   `PADOS_MCP_TOKEN`. Do not write a token into a file that is shared, such as a project's `.mcp.json`.

3. `claude mcp list` should say `Connected`.

4. End the access: `pados mcp client revoke claude-code`. It counts from the next call, also in an open connection.

### What a client can do

| Tool | Scope |
| --- | --- |
| `list_projects`, `list_goals`, `list_tasks` | `projects:read` |
| `search_knowledge` (with evidence ids), `read_evidence` | `knowledge:read` |
| `list_open_decisions` | `decisions:read` |
| `submit_task_draft` | `drafts:write`, only with `--allow-drafts`, 50 a day |

A draft names the client, has no kind of work and starts nothing: a person reviews it on the goal's page, chooses the kind of
work and approves a plan. There is no tool to approve, decide, run, change or delete.

- A project of another client, one above the client's level and one that does not exist give the same answer.
- Every call is written to the event log (`MCP_CLIENT_CALL`: client, tool, outcome, digests; no question and no text). An answer
  that cannot be recorded is not given.
- An open approval is listed with a fixed title: its text can hold paths, commands and arguments, and a client gets none of it.
- Text shaped like a key is removed. An answer has at most 96 KiB; long lists are cut and say so.
- The text of your documents is marked as untrusted. That is a hint for the client's model, not a protection.

**The token is not a wall.** The server runs with your account, started by the client. A program with your account's rights
could also read the PADOS files directly. The token says who asks and limits what this door gives; it isolates nothing.

## 2. Use a tool of an MCP server

PADOS installs nothing. Install the server yourself first, then:

```
pados mcp server add files --project PROJECT_ID -- C:\tools\node.exe C:\tools\files-server\index.js
pados mcp server discover files
pados mcp tool approve files read_text
pados mcp step propose files read_text --project PROJECT_ID --arguments-file arguments.json
```

Approve the step in the Control Center under approvals. The approval shows the whole call. Then:

```
pados mcp step run STEP_ID
```

A server on the web: `--url https://...` (or `http://127.0.0.1:...`) instead of the program, and `--auth-env NAME` for a bearer
token in an environment variable. `--env NAME` passes one variable to a program. PADOS stores names, never values.

- **Registered** is not **discovered**, discovered is not **approved**, and approved is not **validated**. `VALIDATED` means that
  an approved call ended with a well-formed answer, not that the answer is right.
- The approval of a tool is bound to its name, description and schemas. Right before a call PADOS asks the server again; a
  changed tool is not called (`MCP_TOOL_CHANGED`). A changed program file closes all tools (`MCP_SERVER_PROGRAM_CHANGED`).
  PADOS sees the program and the files named in the command, not the libraries they load.
- PADOS reads the approval, the tool, the server, the project and the program files once more **right before the arguments
  leave**, after the server has started and described the tool. Until then a withdrawal stops the call. After that it is with the server.
- PADOS checks the program files before the start and before the arguments leave; it does not lock them. A program that another
  process with your account's rights exchanges in between does start, with the variables you named, but gets no arguments.
- Name the files of the server by absolute path, also as `--name=C:\...`: PADOS pins those. A relative path is not pinned. Places
  on a network (`\\host\share`, `//host/share`, `file://host/...`) are refused; a mapped drive letter is not recognised.
- A server on the web must answer without compression (`MCP_HTTP_ENCODING_UNSUPPORTED`).
- Shells, scripts and package runners (`cmd`, `bash`, `npx`, `uvx`, `docker` ...) are refused as the program.
- PADOS checks the arguments itself. A tool whose schema uses something PADOS cannot check (for example `pattern`) cannot be
  approved. Arguments with a key, or longer than a person can review, are refused.
- The approval counts for the data level the project had when the step was proposed. If the level changes, up or down, the step is
  refused (`MCP_PROJECT_LEVEL_CHANGED`); propose it again. The approval says so when a long command is cut in its text.
- The approval allows one call and is used up when the call starts, also when it fails. It is valid as long as other approvals
  (`PADOS_APPROVAL_TTL_SECONDS`). Withdrawing the tool, disabling the server or cancelling the step stops it before.
- The answer is stored with its digest and a receipt. It is unverified text; PADOS starts nothing because of it.

**What the container does and does not do.** On Windows the server runs at Low integrity in a job object with limits for memory,
time and processes: it cannot write to your files, and everything ends with the call. PADOS refuses to run it from an elevated
terminal. On Linux it is a bounded process group with your account's rights and no memory limit. On both, the server and what it
started end when PADOS is killed. **On neither can PADOS keep a
server from reading your files or using the network.** macOS is not supported. Register only servers you trust.

## 3. Skills

A skill is one Markdown file:

```
---
name: careful-review
version: 1.0.0
purpose: Look for data loss first
inputs: the change, the task
requires:
licence: MIT
source: https://example.org/skills/careful-review
---
Read the whole change before you judge a part of it.
```

`requires` names capability ids the work needs. It is information: a skill grants no permission. The header is one field per line,
not YAML; an unknown field is refused.

```
pados skill add careful-review.md
pados skill enable careful-review --project PROJECT_ID
```

`enable` shows the complete text first. PADOS keeps its own copy and checks its digest at each use. After a change of the file, add
it again with a new version; every project has to enable the new text again. Files with invisible characters or keys
are refused. That includes variation selectors, so an emoji such as a coloured warning sign (U+26A0 U+FE0F) is refused too.

A development factory plan chooses a skill by its digest (`enable` prints this line); the plan's approval covers it:

```json
"skills": [{"name": "careful-review", "sha256": "...", "project_id": "..."}]
```

`pados factory show` prints the text with the plan. A skill that is disabled later stops the run at its next step. The text goes to
the same cloud agents as the repository.

## 4. REA and OpenMAIC

Both adapters are **NOT_LIVE_VALIDATED**: they were tested with local stand-ins, never with the real programs.

```
pados external set-rea --project PROJECT_ID --expected-version 6.4.0 -- C:\tools\node.exe C:\tools\rea\cli.js mcp
pados external health rea
pados external inspect C:\work\app.bin --project PROJECT_ID

pados external set-openmaic --project PROJECT_ID --endpoint http://127.0.0.1:3000
pados external health openmaic
pados external learn "Learn parametric CAD editing" --project PROJECT_ID
pados external learn-status SESSION --project PROJECT_ID
```

REA runs in the same container as an MCP server. If the real REA has to write files on Windows, Low integrity will stop it. OpenMAIC
chooses its own model, possibly a cloud service; PADOS cannot see or limit that. A missing or broken runtime affects only its own
commands.

## Files

`PADOS_EXTENSIONS_DIR` (default `runtime/local/extensions`; in an installation `PADOS_HOME/data/local/extensions`), readable by your
account only. **PADOS backups do not contain this folder yet.** After a restore, add clients and servers again.

## Common refusals

| Code | What to do |
| --- | --- |
| `MCP_CONFIG_FILE_REQUIRED` | Add `--config` with the absolute path of the checkout's `.env`. |
| `MCP_CLIENT_NOT_AUTHORISED`, `_EXPIRED`, `_REVOKED` | Add the client again and give it the new token. |
| `MCP_PROJECT_NOT_AVAILABLE` | The project is not in the client's list or its level is higher than the client's. |
| `MCP_AUDIT_UNAVAILABLE` | The database could not record the call. Nothing was given or sent. |
| `MCP_TOOL_CHANGED`, `MCP_SERVER_PROGRAM_CHANGED` | `pados mcp server discover`, read the tool, approve it again. |
| `MCP_PROJECT_LEVEL_CHANGED` | The project's level changed after the step was proposed. Propose it again. |
| `MCP_SERVER_COMMAND_NETWORK_PATH` | Copy the server to this computer and register that copy. |
| `MCP_DATA_LEVEL_TOO_HIGH_FOR_SERVER` | The project's level is higher than the server's. |
| `MCP_RUNS_AS_ADMINISTRATOR` | PADOS or the terminal runs as administrator. End it and start it normally. |
| `MCP_PERMIT_UNAVAILABLE` | PADOS could not check the approval a last time, so the arguments were not sent. Propose the step again. |
| `MCP_ISOLATION_UNAVAILABLE` | A system without the container. |
| `SKILL_CHANGED`, `SKILL_NOT_ENABLED` | Read and enable the text, and use its digest in the plan. |
