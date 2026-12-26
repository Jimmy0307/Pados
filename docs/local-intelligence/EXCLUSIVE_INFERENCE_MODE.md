# Exclusive Inference Mode

One large local model uses this machine for a while, then the machine is put back as it was. Code:
`src/pados/exclusive_inference/`. It manages resources only: it does not measure, register or authorize the model, and
the model's output stays model output.

## Use

```powershell
pados exclusive plan --config exclusive.json                 # read only, starts nothing: resources, competitors, what would be paused
pados exclusive run --config exclusive.json --approve <plan_id>   # until Ctrl+C
pados exclusive status
pados exclusive restore                                       # after a crash or a closed terminal
```

These are commands of the Python `pados` program (`.venv\Scripts\pados.exe` in a checkout). `--approve` takes the
`plan_id` you reviewed. It covers the configuration and the set of programs, so a changed plan needs a new review.
`--probe-only` measures one generation and restores; `--evaluate FILE` also runs the 22 fixed quality tasks.
Without `--config` the commands read `<PADOS_HOME>/exclusive-inference/config.json`, the file that the web page checks.
PADOS started from its source uses `runtime/local/exclusive-inference/` of its own folder instead of `<PADOS_HOME>/exclusive-inference/`.

```json
{
  "schema": "pados.exclusive-inference.config.v1",
  "runtime": {
    "executable": "D:\\AI\\llama.cpp\\llama-server.exe",
    "model": "D:\\AI\\Models\\...-00001-of-00002.gguf",
    "port": 18080, "context_tokens": 8192, "ready_timeout_seconds": 900
  },
  "suspend": ["C:\\Full\\Path\\To\\player.exe"],
  "unload_ollama": true,
  "min_available_ram_mib": 14336,
  "min_free_vram_mib": 6000,
  "ram_margin_mib": 4096,
  "accept_paging": false,
  "expected_manifest_digest": "sha256:..."
}
```

A split model is named by its first part. All parts must be there, in one folder and with matching headers.
`pados exclusive identity --config exclusive.json` hashes every part and prints the digest for
`expected_manifest_digest`; with it, the server starts only if every byte is the same.

The plan estimates the memory the model needs outside the GPU and refuses with `MODEL_DOES_NOT_FIT` when that plus
`ram_margin_mib` is not available. `accept_paging: true` accepts a model that Windows must read from disk again and
again; the machine can then become very slow for everybody.

## Where the model runs

A server program can run a model on the processor although the computer has a graphics card, for example because it does not find
its CUDA files. The mode therefore asks and reads, and does not conclude anything from the card in the computer:

1. **Before the start** `run` asks the server program for its devices (`--list-devices`, without a model). `plan` starts nothing: it is
   there to look at a configuration, and this program is part of it. It shows the last answer for exactly this file, or that nobody asked;
   `plan --ask-server` starts the program for a moment and asks. The web page never starts it.
   The question has a limit of 30 seconds, for the program and all that it started.
2. A server that sees no device, and has folders `cuda_v<number>` with a CUDA part **directly in its own folder**, is asked again with
   that part, the newest first. This is the layout of Ollama, whose own service does the same. A part is used only when the program then
   lists a device. No other folder is searched, and a link that leads elsewhere is ignored.
3. **After the load** the place is read from what the server itself wrote about its layers and memory. Newer servers write that only at log
   level 4 ("trace"), so PADOS asks for this level where the help of the program names it so. On 2026-12-26 a marker word was sent
   to the `llama-server` of Ollama (build aa16847d7) in plain, streamed, JSON, tool and refused requests: neither the questions nor
   the answers were in its output at level 4 or in the files of the session. Level 5 ("debug") does write them; PADOS never asks for it.

The command, the page, the record of the running session and the receipt name the place:

| `place` | Meaning |
|---|---|
| `ON_CARD` | All layers are on the graphics card |
| `PARTLY` | A part of the layers, or the experts (`cpu_moe`), runs on the processor |
| `PROCESSOR_ONLY` | Nothing is on the card; `reason` says why |
| `UNKNOWN` | The server did not say. It is never shown as "on the card" |

A model that was planned for the card and runs on the processor is treated by what it needs:

- **It fits into the free main memory:** the session runs, with the status `READY_ON_PROCESSOR` in place of `READY`, the reason and what to do.
- **It does not fit:** the start is refused with `MODEL_NEEDS_THE_CARD`, also with `accept_paging`, and everything is put back. If it shows
  only after the load, the server is ended. A large model on the processor would take the memory of the whole computer and be too slow to use.

`gpu_layers: 0` asks for the processor, so that is a plain `READY`.

A session does not start while a model is being measured (`MEASUREMENT_HOLDS_GPU`): the measurement holds the GPU alone and is
not stopped. Wait, or cancel it on the **Models** page. A measurement whose program crashed does not count.

## Use the model while the session runs

The running model appears as the connection `exclusive-session` on **AI models & connections** and on **Models**. It is
there only while its session runs, and PADOS may call only this model then; every other model call on this computer is
refused with `EXCLUSIVE_SESSION_ACTIVE`. Nothing is authorized by itself. The steps are the ones of every local model:

```powershell
pados model measure exclusive-session <model> --license <SPDX id>
pados model register <report> --profile-id <id>
pados model authorize <model_ref> --project <project id>     # a person confirms at the terminal
```

After that, AI Chat and governed tasks can use it. A later session with the same file, server version and window needs no
new measurement. When the session ends, crashes or is being restored, the connection is gone at once and calls fail before
anything is sent. After a crash all model calls stay refused until `pados exclusive restore` has run.

## On the web

The **Models** page shows the state, the paused programs, the last session, and on request a check of this computer: free
memory, what the model needs, which listed programs would be paused, and the exact command. It cannot start or end a
session. That is a deliberate limit: a start pauses programs and runs an executable, and only a person at the computer sees
what this interrupts. Both routes only read.

## Rules

- `suspend` is empty by default. A program is paused only when its full executable path is listed.
- Never paused, even if listed: programs in the Windows directory, other accounts' processes, PADOS's own processes,
  anything that cannot be identified, and the names in `PROTECTED_PROGRAMS` (`config.py`): Microsoft Defender, common
  shells, databases, editors, Python and Node, research tools and AI coding agents. Other security products usually run
  under another account, which protects them. The name list cannot be complete: do not list a program you rely on.
- Nothing is terminated except the model server this mode started, matched by process id and creation time.
- Ollama is asked to release its loaded models; it is not stopped. They load again on the next request.
- Each pause is written to `<PADOS_HOME>/exclusive-inference/active.json` before it happens. Leaving the session for
  any reason stops the server and resumes the programs; `restore` does the same after a crash. A program someone else
  had already paused stays paused.
- On Windows the server ends when PADOS ends, however PADOS ends. On Linux a hard kill in the moment between starting
  the server and recording it can leave the server running.
- The server listens on 127.0.0.1 only and receives no API key or token from the environment.
- "Ready" means the server reports the configured model file and at least the configured context.
- Every session leaves a receipt with resources before, during and after, timings, any failure and the restore result.

A paused program does not give its memory back at once: Windows trims it when the model needs the space. Network
connections of a paused program can time out.

**One session for each PADOS, not for the computer.** The record that refuses a second session belongs to one installation, or to one
checkout of the source. Two of them on one computer do not see each other's session; do not start one in each at the same time.

## Measured on 2026-12-23

Lenovo Legion, RTX 5070 Laptop (8151 MiB), 32 GB RAM, llama.cpp build 13412 (CUDA), 8192 context, nothing paused.
One run of the 22 quality tasks each.

| | qwen3:8b (Ollama) | Qwen4-35B-A3B UD-IQ2_XS (llama.cpp) |
|---|---|---|
| Tasks passed | 18 of 22 | 21 of 22 |
| Median generation | 55.5 tokens/s | 23.7 tokens/s |
| Median task time | 0.8 s | 3.6 s |
| Time to ready | not measured | 37 s |
| Peak VRAM | 6088 MiB (after the run) | 6166 MiB |
| Lowest available RAM | not measured | **179 MiB** |

- The 35B model failed `reason_schedule`; the small model failed `zh_tw_summary`, `reason_schedule_think`,
  `multi_step` and `refuse_unknowable_zh`.
- Twenty-two tasks and one run are a small sample. Most categories have one or two tasks, so a three-task difference is
  an indication, not proof.
- The run started with about 9 GB available and used nearly all of it. Close or list programs first; the example
  asks for 14 GB. Ready time was short partly because the file was in the disk cache; an earlier log shows minutes.

## Which tier does the work

`pados.exclusive_inference.tiers.advise` reads two evaluation files and never a parameter count:

1. a deterministic tool that can do the work;
2. the small model, if it passed at least 80 % of the category's tasks;
3. the large model in an exclusive session, if it did and nobody is waiting;
4. otherwise an escalation **request**. It never sends anything to a cloud service.

It is advice with authority `NONE`, marked `thin_evidence` below five tasks. The model suggestion in AI Chat shows it, from
the last results of `--evaluate` in `<PADOS_HOME>/exclusive-inference/`. Measured profiles, registration, approval and
policy still decide what runs.

## Checked with real programs on 2026-12-24

**Correction of 2026-12-26:** in this run the model was on the processor, and nothing said so. The `llama-server` of Ollama does not find its CUDA
files when it is started directly. The measured memory of that run was the memory of other programs on the card. The steps below are still
true, but they are no evidence for the graphics card.

`scripts/dogfood/exclusive_chat_e2e.py` on Windows 11 with llama.cpp and a 0.5B model: 21 of 21 steps. The command of the page
started the session; another model was refused; the model was measured, registered, and answered in AI Chat and in a
governed call. After the session's process was killed every call was refused until `restore`. A second session needed no new
measurement. The authorization in that script is a test fixture. No program was paused in this run.

## Checked with real programs on 2026-12-26

The same script now has to prove the place of the model: it reads the log of the server of its own session and compares it with the page
and with the measured profile, and `--expect` says what must come out. Windows 11, RTX 5070 Laptop, the `llama-server` of Ollama, a 0.5B model of
469 MiB, 24 of 24 steps in each run:

| | With the card, while another program held 956 MiB of it | A copy of the server without its CUDA files, the same other program |
|---|---|---|
| Place on the page and in the server's log | On the card, 25 of 25 layers | Processor only, "the server sees no graphics card" |
| Measured memory | 643 MiB on the card at most, 513 MiB at least | 604 MiB of main memory, 0 on the card |

What the numbers are: 513 and 604 are what the server reports. 643 is derived, the card after the load minus the card before it, and contains the
memory of the driver. It is read once after the load; what other programs do in that moment is seen only when the difference is larger than the
driver can explain (1024 MiB).

`qwen3-vl:2b-instruct` was measured through an Ollama of its own while the same other program held 956 MiB: 4287 MiB, with the runtime
reporting 3365. Three earlier measurements of the same model had given 5455, 6361 and 4294 MiB.

The first try on the card showed another fault: without the folder of the driver's cache (`APPDATA`) the server compiled its programs for the card at
every start, which took about 54 seconds, and first questions failed. The server now gets this folder.

## Not done

- Not tried: the folder layout of Ollama on Linux, AMD and Intel cards, more than one card, and a real large model that is refused with
  `MODEL_NEEDS_THE_CARD` (tests only).

- Nobody has measured the 35B model through `pados model measure`, so it is not authorized for anything.
- With the memory check of 2026-12-23 the 35B model was refused on this machine: it needs 20,310 MiB and about 13 GB
  were available (`MODEL_DOES_NOT_FIT`, server not started). The table above is from an earlier run without this check.
  The whole path was rehearsed with a 0.5B model and a test process: start, 327 tokens/s, stop, process resumed.
- Pausing real desktop programs was tested with test processes only, not with the owner's programs.
