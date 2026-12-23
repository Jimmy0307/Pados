# Acceptance with two physical computers

Status: `SIMULATED_PASS`, `NOT_LIVE_VALIDATED`. The whole path was tested with a second **process** on one computer, with
TLS and PostgreSQL (`tests/integration/test_device_live_postgres.py`). Nobody has tested it with two computers. This page is
how you do it. It takes two computers in one private network.

## Prepare

1. Follow [ADD_A_SECOND_COMPUTER.md](../local-compute/ADD_A_SECOND_COMPUTER.md) up to `pados node authorize`. Use a project with
   test data only.
2. On the home computer, note the project id and the device id (`pados node list`).

## Part 1: the connection, by script

Run on the home computer. For an installed PADOS add `--home` and its folder. One fixed, public text is sent.

```sh
python scripts/acceptance/device_acceptance.py run     --project PROJECT_ID --device lcn-… --out evidence
python scripts/acceptance/device_acceptance.py cut     --project PROJECT_ID --device lcn-… --out evidence
python scripts/acceptance/device_acceptance.py restart --project PROJECT_ID --device lcn-… --out evidence
python scripts/acceptance/device_acceptance.py cancel  --project PROJECT_ID --device lcn-… --out evidence
```

| Test | What you do when the script asks | Expected |
|---|---|---|
| `run` | Nothing | Identity proven, encrypted, restricted text refused, answer with receipt |
| `cut` | Unplug the network of the device, wait about 30 seconds after `WAITING_DEVICE`, plug it in | One result with a receipt |
| `restart` | Stop `pados node serve` and start it again | `JOB_INTERRUPTED:NODE_RESTARTED` |
| `cancel` | Unplug the network. Plug it in when the script says so | The device was told |

The text takes a slow model a while. If the work ends before you unplug, the test fails with `DEVICE_LOSS_NOT_SEEN`: use a
larger model and repeat.

| Result | Exit code | Meaning |
|---|---|---|
| `LIVE_PASS` | 0 | Every check passed and the device has another address than this computer |
| `FAIL` | 1 | A check failed. Its code is in the file |
| `NOT_CONFIGURED` | 3 | The device is not registered |
| `SIMULATED_PASS` | 4 | Every check passed, but the device is on this computer |

`evidence/device-<test>.json` contains states, codes and digests. It has no address, no credential and no text. PADOS cannot
tell whether another address is another computer: a virtual machine also gives `LIVE_PASS`. Write down which it was.

## Part 2: approved work, on the page

1. Create a goal with one task of the kind **Summarize**, make the plan and approve it.
2. On the goal, choose "Only …" your device under "Where model steps run". Start the run.
3. The job shows the device, its model and, at the end, a receipt. **Devices → Work on devices** shows the same receipt.
4. Repeat it and unplug the device during the work. The page must say 連線中斷，等待裝置. Plug it in: the run ends normally and
   there is one job, not two.
5. Repeat it, unplug, and choose **Cancel this work**.
6. Choose **Take authorization back** while a job runs on the device. The job must fail with `DEVICE_NOT_AUTHORIZED` within a few
   seconds and its answer must not appear.
7. Start once more. The step must not start on the device; nothing may be sent.
8. On the device run `pados node rotate`. Without a restart of `pados node serve` the home computer must be refused at once
   (`pados node probe`). Restart it, remove, add and authorize the device again. An approval from before must not be used:
   `DEVICE_NOT_COVERED_BY_APPROVAL`.

## Clean up

`pados node remove lcn-…` on the home computer. If the join code was shown to anybody, run `pados node rotate` on the device. Then stop `pados node serve` and remove the firewall rule if you made one.
