# Add a second computer

A second computer (a **device**, in the code: Local Compute Node) can run model work for your PADOS. PADOS stays on the
**home computer**: it decides, approves, checks results and keeps the evidence. The device only runs a model and returns text.

Three different things, and only you can do the last one:

| State | Meaning |
|---|---|
| Reachable | The home computer gets an answer |
| Registered | The home computer knows the device's identity, its certificate and its credential |
| Authorized | You allowed named projects and named models, up to `INTERNAL` data |

## Steps

1. **On the device:** install PADOS and a model server that listens on that computer only, for example Ollama with one model.
2. **On the device:** make it a device. Use its own address in your private network.

   ```sh
   pados node init --name "Second computer" --address <its private address>
   pados node serve
   ```

   `init` opens nothing. It makes an identity, a TLS key and certificate and a credential, and prints a **join code**. The join
   code contains the credential: treat it like a password. `--code-file FILE` writes it to a private file instead.
   A code that nobody has used stops working after **one hour**; `pados node code` shows the same code again and gives it another
   hour. Once a home computer has used it, it does not end by itself: see [a new join code](#a-new-join-code).
   PADOS does not change the firewall. If the device cannot be reached, allow port 8765
   there yourself, for your private network only.
3. **On the home computer:** register it. The code is asked for and not shown.

   ```sh
   pados node add
   ```

4. **On the home computer:** authorize it for a project. PADOS shows what you are about to allow and asks you to type part of
   the device's id. This needs a terminal; no page and no API can do it.

   ```sh
   pados node authorize lcn-… --project PROJECT_ID
   ```

5. Open **AI & models → Devices** (裝置). On a goal, choose under "Where model steps run".

| Command on the home computer | What it does |
|---|---|
| `pados node list` | Devices, what they may do, when they last answered, and whether the certificate is pinned |
| `pados node probe` | Ask every device now |
| `pados node revoke lcn-…` | No further work. Work that the device has now is ended there. Also on the page |
| `pados node remove lcn-…` | The same, and forget the device and its credential. Receipts stay |
| `pados node approval-line --project ID` | Print the text that an approval for the product loop needs (see below) |

## Where work runs

Each project has one rule. The answer to "why there?" is kept with every job.

| Rule | Meaning |
|---|---|
| This computer first (default) | A device only when no model of this computer can do it |
| A device first | This computer if no device is ready |
| Only this device | Never anywhere else: if it is not ready, the step does not start and says why |
| Only this computer | Nothing is sent |

A device is a candidate only if it is authorized for the project, answered with its proven identity just now, has a free
place, offers a model that you allowed, and the data class of the work is not above what you allowed. `CONFIDENTIAL` and
`RESTRICTED` work never goes to a device that was added this way. The draft of a
research campaign also stays on this computer: it holds quotes, and a quote does not say how strict its document is. Among several devices the least busy one is taken, then
the order of their ids.

**Pictures never go to a device.** A device gets text only, so its model would describe a picture that it never saw. A step
with pictures runs only on this computer, whatever the rule says. With "Only this device", or when no model here can see
pictures, it stops with `DEVICE_TAKES_NO_PICTURES`; nothing is sent. The approval of such a step names no device, and in a plan
that also has text steps it says that the pictures stay here. The chat does not use devices, and kinds of work that run
without a model (reports, decision analysis, data summaries, Office files) always run on this computer.

**What is sent.** The objective of that one step (the title of the request, when it was routed directly through the API), the text of your request and the text of the documents that belong to it.
Not the facts, decisions, failures and memories that a model on this computer gets as context, no database and no project folder.

**The approval names the devices.** When you are asked to approve a plan or a request with a model step, the text says which
devices your rule allows at that moment, and whether the text goes there first or only when this computer has no ready model.
Its last line names each device by its id **and the SHA-256 of its certificate**, so another computer with the same id is not
covered. That is the limit for this work. If you widen the rule later (another device, or "a device first"), nothing is sent for work
that is approved already: the step stops with `DEVICE_NOT_COVERED_BY_APPROVAL`, or runs on this computer when it can. Set
the rule back, or cancel the run and ask for a new approval. Approvals from before this version do not have this line, so
their work stays here.

In this version every step that a local model does (**summarize**, also with project documents) can run on a device. The
models of a device are not measured by PADOS, and jobs say so.

**The product loop** can use a device with `PADOS_PRODUCT_LOOP_PROVIDER=COMPUTE_NODE`. The same rules hold. Whoever asks for
the approval of such a run writes its text, so that text must end with the output of `pados node approval-line --project ID`.
Without it the run stops with `DEVICE_NOT_COVERED_BY_APPROVAL` and nothing is sent. Such a run always goes to the device, because
nobody looks for a model of this computer first, and the text says so. A text that allows a device only "if this computer has
no ready model" does not cover it: print the text again and ask for a new approval.

## Taking something back

PADOS asks again whether the device may have the work before every send, also a repeated one after a lost connection, about once
a second while the device works, and before it accepts the answer. It reads the list of devices, your rule, the approval, the
project and the level of the project and of each document. What it cannot read counts as "no".

| What you change during the work | What happens |
|---|---|
| `revoke`, `remove`, another certificate, a model that is no longer allowed | The job is ended on the device and an answer is not accepted |
| The rule excludes the device, or becomes "this computer first" | The same |
| The approval is revoked or expires, or the project is archived | The same |
| The project or a document gets a level above the device's | The same |

If the device cannot be reached at that moment, the page says "Ended here; the device has not confirmed it yet" until the
device confirmed it. A device that you removed cannot confirm any more; the record then says `DEVICE_REMOVED_BEFORE_IT_CONFIRMED`.
**What was sent before the change was already read by the device.** PADOS can end the work and delete its copies, not undo that.

## What stays on the device

| What | How long |
|---|---|
| The text of the work | Only in the memory of the running `pados node serve`, until the job ended. Not on the disk. The model server on that computer has its own rules |
| The answer | In a file until the home computer recorded the result, or the job was cancelled. If neither message arrives, one hour (`answer_seconds` in `node.json`, 60 to 86400) |
| The record of a job: ids, state, times, sizes and digests, no text | The newest 500, at most 7 days |

The folder is private to the account that runs the device (POSIX mode 0700; on Windows an access list). `serve` refuses to start
if another account can open it. Deleting a file does not overwrite the disk: use disk encryption if that matters.

## A new join code

An unused join code ends after one hour. A used one is the key of the home computer and does not change by itself. After `revoke` and `remove` the device still accepts it from anybody who has it. Make a
new one when somebody else may have seen the code, when a home computer was lost, sold or replaced, or when the device was removed
from a computer that is not yours any more.

1. **On the device:** `pados node rotate`. The old credential is refused from that moment, also by a `serve` that still runs. The
   certificate is new too, and stored answers are deleted. Stop `pados node serve` and start it again.
2. **On the home computer:** `pados node remove lcn-…`, `pados node add` with the new code, `pados node authorize lcn-… --project PROJECT_ID`.
3. Work that was approved before names the old certificate: ask for a new approval.

## If the connection is lost

The home computer stores a request id before it sends anything. While the device does not answer, the page says
**"Connection lost, waiting for the device"** (連線中斷，等待裝置) and you can cancel.

| What happened | Result |
|---|---|
| The device comes back in time | PADOS asks for the same request. It is not run twice, and one result is recorded |
| The device was restarted during the work | It says `INTERRUPTED`. The job fails with `JOB_INTERRUPTED:NODE_RESTARTED`. A step of a plan, which only reads, is tried once more as a new job; nothing else is repeated |
| The home computer was restarted | The device keeps working. The run goes on by itself after the start and asks for the same request. After a crash this can take up to three minutes |
| You cancel the run | The job on the device is ended too |
| You cancel while it is away | The job is cancelled here. The device is told when it comes back, and the page shows until then that it has not confirmed it |
| It does not come back within the time of the job plus the waiting time | The job fails with a clear code |

Every minute PADOS asks each device once for its state, all at the same time, so a slow one does not delay the others. A state that is too old is shown as "Not checked recently", not as online.

## Connection

- TLS 1.3 or 1.2 with the device's own certificate. The home computer accepts exactly the certificate from the join code.
- Plain HTTP is refused, except on the same computer. Public addresses are refused on both sides.
- An answer of a device is limited: no compression, 1 MiB (a result 16 MiB), and one time limit for the whole exchange. A result
  with control characters is refused with `DEVICE_ANSWER_NOT_PLAIN_TEXT`, a record of the wrong form with `NODE_RECEIPT_INVALID`.
- A device accepts 64 connections at once and 16 from one address, and closes one that does not finish its TLS handshake in 10
  seconds or its request in 15. This limits a careless or hostile neighbour in your network; it is not a protection for the Internet.
- An overlay network such as Tailscale (`100.64.0.0/10`) needs `--overlay` on the device.
- The device measures its own memory and graphics memory. "Not measured" means that it could not.

## A model that is spread over several computers (exo and similar)

`NOT_LIVE_VALIDATED`: PADOS was never tested with a real exo cluster. PADOS has no part that knows such a program. It needs
only that one member offers an OpenAI-compatible address **on itself**. On that computer:

```sh
pados node init --name "Cluster" --address <its private address> --openai-url http://127.0.0.1:52415
```

What the address must do is fixed by `tests/compute_node/test_shared_runtime_recipe.py`: `GET /v1/models` lists the models,
`POST /v1/chat/completions` answers without streaming, and a cluster that loses a member answers with an error or an empty
answer, never with half a text called complete. For PADOS the cluster is **one** device: it cannot see the other members,
and the data also goes to them. Authorize it only if you trust all of them.

## Two real computers

Not tested by the authors. [DEVICE_ACCEPTANCE_RUNBOOK.md](../operations/DEVICE_ACCEPTANCE_RUNBOOK.md) tells you how to test it.
