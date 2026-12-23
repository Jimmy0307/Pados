# Exclusive Inference Mode

One large local model uses this machine for a while, then the machine is put back as it was. Code:
`src/pados/exclusive_inference/`. It manages resources only: it does not register, admit or route the model, and the
model's output stays model output.

## Use

```powershell
pados exclusive plan --config exclusive.json                 # read only: resources, competitors, what would be paused
pados exclusive run --config exclusive.json --approve <plan_id>   # until Ctrl+C
pados exclusive status
pados exclusive restore                                       # after a crash or a closed terminal
```

These are commands of the Python `pados` program (`.venv\Scripts\pados.exe` in a checkout). `--approve` takes the
`plan_id` you reviewed. It covers the configuration and the set of programs, so a changed plan needs a new review.
`--probe-only` measures one generation and restores; `--evaluate FILE` also runs the 22 fixed quality tasks.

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

It is advice with authority `NONE`, marked `thin_evidence` below five tasks, and is not connected to the worker router:
measured profiles, registration, approval and policy still decide what runs.

## Not done

- The model is not a measured profile or a registered compute node, so governed work cannot use it. Split GGUF files
  have an identity now, but nobody has measured this model through `pados model measure`.
- With the memory check of 2026-12-23 the 35B model was refused on this machine: it needs 20,310 MiB and about 13 GB
  were available (`MODEL_DOES_NOT_FIT`, server not started). The table above is from an earlier run without this check.
  The whole path was rehearsed with a 0.5B model and a test process: start, 327 tokens/s, stop, process resumed.
- Pausing real desktop programs was tested with test processes only, not with the owner's programs.
