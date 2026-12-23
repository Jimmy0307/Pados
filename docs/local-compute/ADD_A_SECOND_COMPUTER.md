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
   code contains the credential: treat it like a password. `--code-file FILE` writes it to a private file instead, and
   `pados node code` shows it again. PADOS does not change the firewall. If the device cannot be reached, allow port 8765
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
| `pados node list` | Devices, what they may do, when they last answered |
| `pados node probe` | Ask every device now |
| `pados node revoke lcn-…` | No further work. Also on the page |
| `pados node remove lcn-…` | Forget the device and its credential. Receipts stay |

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
`RESTRICTED` work never goes to a device that was added this way. Among several devices the least busy one is taken, then
the order of their ids. Only the prompt of that one step is sent; no database, no memory and no project folder.

**The approval names the devices.** When you are asked to approve a plan or a request with a model step, the text says which
devices your rule allows at that moment, and whether the text goes there first or only when this computer has no ready model.
That is the limit for this work. If you widen the rule later (another device, or "a device first"), nothing is sent for work
that is approved already: the step stops with `DEVICE_NOT_COVERED_BY_APPROVAL`, or runs on this computer when it can. Set
the rule back, or cancel the run and ask for a new approval. A narrower rule counts at once. Approvals from before this
version name no device, so their work stays here.

In this version every step that a local model does (**summarize**, also with project documents) can run on a device. The
level of the project and of each document is read again right before sending; the strictest one decides. The product loop can use a device too:
`PADOS_PRODUCT_LOOP_PROVIDER=COMPUTE_NODE`. The models of a device are not measured by PADOS, and jobs say so.

## If the connection is lost

The home computer stores a request id before it sends anything. While the device does not answer, the page says
**"Connection lost, waiting for the device"** (連線中斷，等待裝置) and you can cancel.

| What happened | Result |
|---|---|
| The device comes back in time | PADOS asks for the same request. It is not run twice, and one result is recorded |
| The device was restarted during the work | It says `INTERRUPTED`. The job fails with `JOB_INTERRUPTED:NODE_RESTARTED`. A step of a plan, which only reads, is tried once more as a new job; nothing else is repeated |
| The home computer was restarted | The device keeps working. The run goes on by itself after the start and asks for the same request. After a crash this can take up to three minutes |
| You cancel the run | The job on the device is ended too |
| You cancel while it is away | The job is cancelled here. The device is told when it comes back |
| It does not come back within the time of the job plus the waiting time | The job fails with a clear code |

Every minute PADOS asks each device once for its state. A state that is too old is shown as "Not checked recently", not as online.

## Connection

- TLS 1.3 or 1.2 with the device's own certificate. The home computer accepts exactly the certificate from the join code.
- Plain HTTP is refused, except on the same computer. Public addresses are refused on both sides.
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
