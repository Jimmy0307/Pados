# AI runtimes, models and AI Chat

For the person who operates PADOS on one computer. Code: `src/pados/runtime_plane/`, `src/pados/chat/`,
`src/pados/providers/`, `src/pados/local_intelligence/`. One large model that needs the whole machine is a separate
mode: [EXCLUSIVE_INFERENCE_MODE.md](EXCLUSIVE_INFERENCE_MODE.md).

## What a runtime may do

| Kind | Where | Model identity | Streams | Can be stopped |
|---|---|---|---|---|
| Ollama | this computer | digest reported by Ollama | yes | yes |
| llama.cpp (`llama-server`) | this computer | hash of the GGUF file or of all its parts | yes | yes |
| OpenAI-compatible server | this computer | **stated by you** | yes | yes |
| Enterprise gateway | the address in its contract; may be outside this network | reported by the gateway, not measured | no | not once a call has started |

- An OpenAI-compatible server does not say which weights it serves. PADOS records your statement as `OWNER_DECLARED`
  and cannot notice an exchanged model. Prefer Ollama or llama.cpp.
- A server at another private address can be entered and is shown, but it is not used for measured work: a measurement
  is about this computer.
- Claude Code and Codex are listed as workers. They work on approved tasks and are not available in AI Chat.

## From a model to its first answer

Reachable, measured, registered and authorized are four separate steps. The page **Models** shows the state of every
model and the exact command for the next step. Measuring and authorizing have no web route.

```powershell
pados model measure ollama-local qwen3:8b --license Apache-2.0   # minutes; uses the GPU alone
pados model register <report> --profile-id <id>                  # the command is printed at the end
pados model authorize <model_ref> --project <project id>         # a person confirms at the terminal
pados model revoke <model_ref>
```

- `PADOS_MODEL_CATALOG` and `PADOS_COMPUTE_NODES_CONFIG` must name the two files. The commands print the missing lines
  for `.env`; they do not edit it.
- `MODEL_STORE_NOT_FOUND`: the Ollama server uses another folder than your terminal. Give it with `--models-dir`.
- A measurement holds for one model file, one runtime version and one device. After a runtime update, measure again.
- A server with a fixed window must run with 8192 tokens to be measured.
- A gateway model is not measured. A person authorizes it for the exact contract:
  `pados model authorize-gateway <provider> <model> --project <project id>`. A changed contract needs a new one.
  This is the one way in which project text can leave the computer; look at the address before you confirm.

## Let PADOS start llama.cpp

```powershell
pados runtime configure my-llama --executable <llama-server.exe> --model <file.gguf> --port 18090
pados runtime start my-llama
pados runtime status
pados runtime stop my-llama
```

`configure` names a program that PADOS may run, so it needs a person at the terminal. Start and stop are also on the
Models page, with the control token. PADOS stops only a server it started, matched by process id and creation time. The
server keeps running when the command or PADOS ends. A start is refused when the model does not fit into the free
memory (`MODEL_DOES_NOT_FIT`).

## Connections

**AI models & connections** adds, edits, disables and removes connections. Everything except disabling and testing
needs the control token. A new connection is off. Removal is refused while an authorized model, a server started by
PADOS or a running call uses it; the page lists these and the command that ends each. The connection `ollama-local`
comes from `OLLAMA_BASE_URL` and can only be disabled.

## Reservation, queue and failures

Each call reserves its place before it starts, in a file that all PADOS processes on this computer share.

| Setting | Default | Meaning |
|---|---|---|
| `PADOS_LOCAL_LLM_CONCURRENCY` | 1 | calls at the same time per GPU |
| `PADOS_MODEL_QUEUE_LENGTH` | 8 | waiting calls; the next one gets `MODEL_QUEUE_FULL` |
| `PADOS_MODEL_QUEUE_WAIT_SECONDS` | 120 | longest wait, then `MODEL_QUEUE_TIMEOUT` |
| `PADOS_CHAT_TIMEOUT_SECONDS` | 180 | longest answer in AI Chat |

- The reservation of a process that ended is released by the next caller. A measurement and Exclusive Inference Mode
  take the whole GPU.
- A connection error is tried once more, only while no text has arrived. Repeated failures open the circuit breaker.
- Another model answers only if you allow it for that question, only if it is authorized for the project and its
  classification, and never from a local model to a gateway. The answer says which model failed.

## AI Chat

- Only models that are authorized for the project and its data classification can be chosen. A project whose
  classification PADOS does not know sends nothing.
- Project Markdown files and documents of the knowledge base can be given as context: chosen by you (up to 20 of each), or
  found by the question. A chosen document is given whole if it fits, otherwise its best passages. What did not fit is
  listed. A file that contains something that looks like a key is not sent.
- A follow-up such as "and the second one?" is searched twice: alone, and together with your question before it. No model
  rewrites the question. The answer says when the earlier question was used.
- `[S1]` in an answer refers to a given passage. A reference to anything else is shown as unverified. A resolved
  reference proves that the passage was given, not that it supports the sentence. A source from the knowledge base has a
  button that opens the passage in its surroundings.
- Every answer is unverified model output. The chat has no tools. **Create a work request** opens the work page with a
  draft; nothing is sent before you review it.
- The server saves the answer every quarter of a second. Reloading the page continues it. **Stop** closes the
  connection to the runtime, which ends the generation. If PADOS itself is killed, the saved part stays and is shown as
  interrupted.
- **Going on in a new conversation.** The page offers it when earlier questions no longer fit into the window and when the
  conversation is full (about 200 questions). You choose: the selected model on this computer writes a summary, or the
  last questions and answers are carried over without a model. You read the text and can change it; only then does the
  new conversation start. The text stays marked as unverified model output, is sent as data in its own frame, counts in
  the window, and keeps the strictest level and all sources of what it covers, so it is held back like an answer. The
  call is recorded as `CHAT_SUMMARY`. If the model fails, the last questions and answers are already in the editor. A
  summary is never written by a gateway model, and the earlier conversation is not changed.
- Conversations are in the operational database (migration `20261223_0022`). Deleting one needs the control token and
  removes its text; the usage record stays.

- Earlier answers of the conversation are sent again only while every source behind them may still be sent. A document that
  was removed, or that has a higher level now, ends the history before that answer; the answer says how many turns were
  held back. The same question is asked once more right before the text leaves, and before a retry: a question that waited
  in the queue while a level was raised fails with `CHAT_SOURCES_CHANGED` and sends nothing. Text that already left cannot
  be called back.

`pados.chat.context.ContextSource` is the port for retrieval: `ProjectMarkdownSource` (files) and `KnowledgeSource`
(knowledge base), joined by `ProjectSources`.

## Usage and cost

Each number says `MEASURED` (the runtime counted it), `ESTIMATED` (PADOS computed it from the text) or `UNKNOWN`. A sum
is as good as its weakest part. PADOS knows no prices. You enter one per connection and model, with the control token;
without it the cost is unknown, not zero. A new price does not change earlier costs. Worker calls refer to their job and
its receipt.

## Checked with real programs on 2026-12-24

`scripts/dogfood/chat_e2e.py --playwright` on Windows 11 with Ollama 0.40.22 and `qwen3:8b`: 26 of 26 steps, among them a
follow-up question, a summary that starts a new conversation, stop, a killed server, a reload in mid-answer and an instruction hidden in a document. The authorization in that script
is a test fixture. Not checked with a real server: an enterprise gateway in AI Chat, more than one GPU, Linux.
