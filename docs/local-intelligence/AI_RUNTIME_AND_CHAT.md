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
- Claude Code and Codex are listed as workers that were found, with the note that PADOS gives them no work requests: no
  executor exists for that. `pados factory` can use them for a development run. They are not available in AI Chat.

## From a model to its first answer

Reachable, measured, registered and authorized are four separate steps. The page **Models** shows the state of every
model and the exact command for the next step. With the control token the page also measures, registers and revokes.
Authorizing has no web route: a person confirms it at the terminal.

`pados ai setup` (`src/pados/cli/ai_setup`) leads a person through all four with numbered choices. It calls the functions of the commands
below, so the checks, records and audit entries are the same, and it needs a real terminal: without one it refuses, it has no option that
answers for the person, and only the typed word `yes` agrees (in Chinese also 「同意」). It also writes `PADOS_CHAT_PROVIDER` and `PADOS_CHAT_MODEL` into the
configuration of an installation. AI Chat finds every authorized model without them; kinds of work such as `SUMMARIZE` do not and answer
`LOCAL_MODEL_NOT_READY`. For a cloud model it makes the connection switched off and without a project, then writes the permission and the
connection together: a conflict or an interruption takes the permission back. Switching a connection on or widening its projects can make
earlier permissions count again. The setup computes them before it asks, names each one, and computes them again right before it writes;
when they differ from what was shown, it writes nothing. The level is `PUBLIC` unless the person chooses `INTERNAL`; a project above that
level is not part of the permission. The key goes to the address of the service when the models are listed. For an address or a key name
that a person typed, the setup asks before that.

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
- **Measuring from the page:** one at a time, and only while no other model work uses or waits for the GPU and no exclusive
  session runs; otherwise it is refused, not queued. Meanwhile other calls to a local model wait and may give up. **Cancel**
  takes effect after the present answer. The model is unloaded and loaded several times: do not use it with another program.
  A short first look, and every later unloading, notices such use and ends the measurement at once
  (`MODEL_USED_DURING_MEASUREMENT`). Use between two unloadings is not noticed. The measurement ends with the server; the page then says so and nothing of it is used.
  The page takes the model folder from the settings or from the running Ollama itself, and only the one whose manifest has the
  digest that Ollama reports; you cannot type one there. It takes no network folder from Ollama. For another folder, or to
  record a licence, use the command.
- Registering gives no authorization, but one that exactly this model had before takes effect again. The page then says for
  how many projects and asks first; the server refuses the registration without that answer.
- A measurement that ended with PADOS leaves a folder, which is removed when the next one starts from the page. Other folders
  without a result are only named there.
- **Revoking from the page** takes effect at the next call. An answer that is being written is finished.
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
- If the list of running model work (`reservations.json`) is damaged, no local model work starts, because PADOS cannot tell
  whether the GPU is free. Stop PADOS (`pados down`) and run `pados model reset-work-list`: it renames the damaged file, only
  when no other PADOS process and no exclusive session runs.
- A connection error is tried once more, only while no text has arrived. Repeated failures open the circuit breaker.
- In AI Chat another model answers only if you allow it for that question, only if it is authorized for the project and its
  classification, and never from a local model to a gateway. The answer says which model failed.
- A governed task changes its model once at most, only when the first one failed before any text arrived, and only to
  another authorized model on this computer. The evidence of the job names both (`chosen_by`, `fallback_from`).
- The order of candidates is: measured for the kind of work, fits into the free memory, lowest measured success rate,
  already loaded, time to the first word. The same facts always give the same order.

## AI Chat

- Only models that are authorized for the project and its data classification can be chosen. A project whose
  classification PADOS does not know sends nothing.
- **Suggest a model** compares the authorized models on this computer for a kind of question and says why. It never suggests
  a gateway and changes nothing until you take the suggestion. A gateway is never selected by itself.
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
- Each answer records every document that it rests on, also those that it knows only from earlier answers. Answers written
  before this was recorded, and everything after them in the same conversation, are not sent to a cloud model
  (`HISTORY_ORIGINS_UNKNOWN`); models on this computer still get them, judged by all documents of the conversation up to there.
  Start a new conversation and repeat there what the cloud model needs to know.

`pados.chat.context.ContextSource` is the port for retrieval: `ProjectMarkdownSource` (files) and `KnowledgeSource`
(knowledge base), joined by `ProjectSources`.

## Sending one question to a cloud model

**No local answer? See cloud options** makes an offer only when no local model may answer, the text does not fit into any
local model, local answers to this question failed at least twice, or the quality results say that no local model is good
enough for this kind of work. Looking at the offer sends nothing.

- The offer names the provider and its address, how many earlier turns and which documents would leave, the project's level,
  the estimated and the highest possible cost, and the monthly limit.
- CONFIDENTIAL and RESTRICTED projects get no offer. A document above the level is left out.
- Each approval is for one question. PADOS makes the offer again at that moment; if the text, the documents, the model, its
  address or the price changed, it sends nothing (`CLOUD_OFFER_CHANGED`). The audit record is written first, without the
  text; if it cannot be written, nothing is sent (`AUDIT_NOT_WRITTEN`). Asking again needs a new approval.
- The approved highest cost also binds later attempts: if the price rose while the question waited, nothing more is sent.
- If the limits of a model were lowered while a question waited, it is not sent (`MODEL_LIMITS_CHANGED`). Ask again.
- Governed tasks have no such offer.

## Usage and cost

Each number says `MEASURED` (the runtime counted it), `ESTIMATED` (PADOS computed it from the text) or `UNKNOWN`. A sum
is as good as its weakest part. PADOS knows no prices. You enter one per connection and model, with the control token;
without it the cost is unknown, not zero. A new price does not change earlier costs. Worker calls refer to their job and
its receipt.

**Monthly spending limit.** On **AI capacity & usage** or **Settings** you set the most a gateway may cost in a calendar month
(UTC). Only the control token can change it, and every change is in the audit log.

- Before each call PADOS reserves the most this call can cost, under one lock for all PADOS processes on this computer, and
  refuses the call when the month could pass the limit (`SPENDING_LIMIT_REACHED`). Two calls at the same moment cannot both
  take the last amount.
- A gateway with a limit but without a price gets no calls (`SPENDING_COST_UNKNOWN`). PADOS never guesses a price.
- When a call ends without reported tokens, the full reserved amount stays counted, as `UNKNOWN`. So does the reservation of a
  process that died. Only a call that certainly never reached the gateway gives its amount back. When a question is sent again, each
  attempt that may have arrived keeps its own amount. The same holds when anything else goes wrong after the text left, for example
  a full disk, and when the reported tokens cannot be true.
- No amount in the spending record may be below zero. Where an earlier version wrote one, PADOS counts this month again from the usage
  records.
- The limit is as right as the prices you entered. It does not see what other programs spend with the same key. Set a limit
  at the provider too. A gateway that a remote compute node calls is not covered.

## Pictures

**Models** says in one list which of the following work on this computer now, and why the others do not.

**Which model gets a picture.** Only one that is known to look at pictures: Ollama lists it, or a llama.cpp server says that
it loaded a projector file. For any other server or gateway nobody knows, and **Check whether it sees pictures** shows the
model a picture with four made digits. It gets pictures only after it named all four in order; a model that guesses has one chance
in ten thousand. The name of a model proves nothing. This says that a model
sees, not how well: PADOS does not measure the quality of answers about pictures.

**In AI Chat** you attach a PNG or JPEG file from this computer or from the project folder, at most 4 for a question and 40 for a
conversation.

- The content decides the type, not the name. Limits: 8 MB, 24 million pixels, 12,000 pixels on one side. The page redraws a
  larger picture, or one in another format, as JPEG of at most 2048 pixels, and says so.
- **Photographs on their side.** Telephones often store a photograph lying and add a note that a viewer has to turn it. Browsers
  follow the note, model programs do not. PADOS never sends such a file: the page draws it upright, also one from the project
  folder, and attaches that. The model gets the pixels you see.
- PADOS builds a new file from the picture data alone. Place, camera, author and other metadata, and anything after the end of
  the picture, are gone before it is stored. Metadata that a program painted into the picture stays, of course.
- Bytes that belong to no pixel are refused or dropped: behind the coded rows of a PNG, in its end mark or palette, in the
  segments of a JPEG. Not found: data hidden in the pixels themselves, or in the values of a JPEG table or its coded data. That
  needs a decoder, and the server has none.
- A picture counts in the window, as an estimate of at least 768 tokens. What does not fit is refused.
- It goes with one question only. A later question does not send it again; **Use for the next question** does.
- Text inside a picture is data, like a document. The chat has no tools, so it can cause no action. It can still mislead the
  model: read the answer with that in mind.
- A cloud model gets a picture in the two ways it gets text. **See cloud options** makes an offer that names the pictures, and you
  approve it. If you choose an authorized gateway model in the model list yourself, sending the question is your consent: there
  is no second question, and the picture leaves this computer. PADOS never selects a gateway model by itself. In both cases the
  model must have passed the check, the project's level must be allowed, the gateway's contract needs a place for pictures, and
  their most expensive case (60,000 tokens each) counts against the spending limit.
- The check itself is a call. It appears in **AI usage** as `PICTURE_CHECK`, also when it failed after it was sent. A wrong key, a
  rate limit or a server that is down says nothing about the model, so nothing is kept then.
- Pictures are kept in the database with their conversation. A backup has them; deleting the conversation deletes them. PADOS has
  no command that deletes a project and none that exports a conversation. When a project's row goes, its pictures go too.
- The file's level counts: a picture that the knowledge base knows with a higher level than the project is refused.

**As a work request.** The kind **Describe or read pictures with a local model** makes a draft from up to 4 pictures of the
project folder. The approval shows each path with the start of its SHA-256, and is bound to all of it; a file that changed since then ends the step with
`WORK_PICTURE_CHANGED`. The approval names no model: when the step runs, PADOS takes an authorized model on this computer that sees
pictures, and during an exclusive session the model of that session if it is one. The result names it. A photograph stored on
its side is refused before anybody approves (`PICTURE_LIES_ON_ITS_SIDE`): turn and save it, or ask about it in AI Chat. The copies
that a job got are removed when it ends; its record keeps their paths and digests. The draft is never a result to accept.

**llama.cpp.** Give the projector file of the model: `pados runtime configure <id> … --projector <mmproj.gguf>`. Its size counts
when PADOS checks the memory. For a server that you start yourself, name the file in the connection (`projector`, on the page
**Projector file for pictures**). The file is part of the model's digest: with another projector, or with one named for the first
time, the model must be measured and authorized again. The server does not report which file it loaded, so PADOS relies on the
name you gave. Without a name such a model gets no pictures (`PROJECTOR_NOT_NAMED`).

**Making pictures.** PADOS brings no model for it. A server on this computer that has the OpenAI images endpoint
(`/v1/images/generations`), for example LocalAI or the server of stable-diffusion.cpp, can be used in AI Chat: add it as an
OpenAI-compatible connection at `http://127.0.0.1:<port>`, enter the **model that makes pictures**, set its level and projects,
and enable it. The result is kept in the conversation with its SHA-256, the words it was made from and the mark "Made by a
model". It is no evidence of anything. PADOS follows no address that such a server sends instead of a picture.
Tested with a simulated server only.

## Downloading a model

```powershell
pados model pull qwen3-vl:2b-instruct                      # from Ollama's public registry, through your Ollama
pados model pull https://<address>/model.gguf --sha256 <64 digits>
```

- PADOS asks the publisher first and shows size, licence, digest and free disk space. Nothing is downloaded before you type the
  six characters it shows. If the publisher offers something else a moment later, nothing starts (`DOWNLOAD_OFFER_CHANGED`).
- Ctrl+C stops it. The same command goes on where it stopped.
- Hugging Face states the SHA-256 of a file itself, and PADOS pins the address to the present revision. Any other address needs
  the SHA-256 from you. A file with another digest is removed.
- Only https addresses on the public internet are contacted, without a key and without a proxy. A model behind a login cannot
  be downloaded here.
- The **Models** page does the same with the control token. A paired browser sees the downloads and gets the command.
- GGUF files go to the folder `models` beside the provider settings. The page shows the path.
- A downloaded model is not usable yet: it is measured, registered and authorized like any other.

## Embeddings and reranking

- **Embeddings** come from the pinned local model of the document pack, not from a connection on the models page.
- **Reranking** runs as `SHADOW`: it is recorded and never changes an order.

## Checked with real programs on 2026-12-24

`scripts/dogfood/chat_e2e.py --playwright` on Windows 11 with Ollama 0.40.22 and `qwen3:8b`: 26 of 26 steps, among them a
follow-up question, a summary that starts a new conversation, stop, a killed server, a reload in mid-answer and an instruction hidden in a document. The authorization in that script
is a test fixture. Not checked with a real server: an enterprise gateway in AI Chat, more than one GPU, Linux.

`scripts/dogfood/picture_e2e.py` with `qwen3-vl:2b-instruct`: 14 of 14 steps, among them the digits of a made picture, a picture
with an order painted into it (nothing happened, the question was answered), an approved draft, and a picture that changed after the
approval. A JPEG that is stored on its side was refused in the chat and for a draft; the model then read the digits of the copy that
the page's own code drew of it in Chromium. In an earlier run the model came through PADOS' own download service, with a cancel and
a resume, as did a 104 MB GGUF file from Hugging Face. Simulated only: a server that makes pictures, pictures through a gateway. Not run: llama.cpp with a projector file,
and the typed confirmation of `pados model pull`, which needs a person.
