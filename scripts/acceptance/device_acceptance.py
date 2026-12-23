# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance of a second physical computer, run by its owner on the home computer.

Register and authorize the device first (docs/operations/DEVICE_ACCEPTANCE_RUNBOOK.md). Then, on the home computer:

  python scripts/acceptance/device_acceptance.py --project PROJECT_ID --device LCN_ID --out DIR [--home HOME] SCENARIO

  run      sends one fixed, public text and checks the device's identity, the answer's digest and the receipt
  cut      the same, while you disconnect the device from the network and connect it again
  restart  the same, while you stop ``pados node serve`` on the device and start it again
  cancel   the same, while the device is disconnected; the work is cancelled here and the device is told afterwards

LIVE_PASS needs a device at another address than this computer. A device on this computer can only end as
SIMULATED_PASS. The evidence file DIR/device-<scenario>.json holds states, codes and digests; no address, no credential,
no text. It proves the device path, not the governed run on top of it: the runbook does that part on the page.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from external_evidence import (  # noqa: E402
    EXIT_CODES,
    NOT_CONFIGURED,
    Check,
    Finding,
    check,
    evidence,
)

from pados.compute_node.approval_notice import ApprovedDevices, TargetMode, named  # noqa: E402
from pados.compute_node.chat_adapter import DeviceCallFailed, DeviceChatProvider, DeviceWork  # noqa: E402
from pados.compute_node.config import is_loopback_host  # noqa: E402
from pados.compute_node.device_registry import DeviceError, device, load_registry, registry_path  # noqa: E402
from pados.compute_node.dispatch import Dispatch, DispatchState, DispatchStore  # noqa: E402
from pados.compute_node.enrolment import check_device  # noqa: E402
from pados.compute_node.monitor import deliver_cancellations  # noqa: E402
from pados.compute_node.permission import LEVEL_REFUSED, Standing  # noqa: E402
from pados.compute_node.registry import NodeRegistration  # noqa: E402
from pados.config import Settings, get_settings  # noqa: E402
from pados.enterprise.classification import DataClassification  # noqa: E402

SCENARIOS = ("run", "cut", "restart", "cancel")
PROMPT = "Write a numbered list of 60 common household objects, one short sentence about each. Public test text."
SAME_COMPUTER = "DEVICE_IS_THIS_COMPUTER"
WORK_SECONDS = 600.0
CANCEL_DELIVERY_SECONDS = 300.0
ASK = {"cut": "Disconnect the device from the network NOW. Connect it again about 30 seconds after 'WAITING_DEVICE' appears.",
       "restart": "Stop 'pados node serve' on the device NOW (Ctrl+C). Start it again when 'WAITING_DEVICE' appears.",
       "cancel": "Disconnect the device from the network NOW. The work is cancelled here when 'WAITING_DEVICE' appears."}


@dataclass
class Trial:
    """One piece of work and the states it went through."""

    settings: Settings
    work: DeviceWork
    say: Callable[[str], None]
    cancel: threading.Event = field(default_factory=threading.Event)
    seen: list[str] = field(default_factory=list)
    code: str | None = None
    receipt: str | None = None

    def store(self) -> DispatchStore:
        return DispatchStore(load_registry(registry_path(self.settings)).state_dir)

    def current(self) -> Dispatch | None:
        return self.store().load(self.work.request_id)

    def _send(self) -> None:
        provider = DeviceChatProvider(self.settings, self.work, standing=_standing(self.settings, self.work),
                                      cancelled=self.cancel.is_set)
        try:
            provider.run(PROMPT)
            self.receipt = (provider.last_evidence or {}).get("device", {}).get("receipt_hash")
        except DeviceCallFailed as exc:
            self.code = exc.code

    def _look(self, scenario: str) -> None:
        item = self.current()
        if item is None or (self.seen and self.seen[-1] == item.state.value):
            return
        self.seen.append(item.state.value)
        self.say(f"  {item.state.value}")
        if item.state is DispatchState.RUNNING and self.seen.count("RUNNING") == 1 and scenario in ASK:
            self.say(ASK[scenario])
        if item.state is DispatchState.WAITING_DEVICE and scenario == "cancel":
            self.cancel.set()

    def follow(self, scenario: str) -> None:
        sender = threading.Thread(target=self._send, daemon=True)
        sender.start()
        while sender.is_alive():
            self._look(scenario)
            time.sleep(0.05)
        self._look(scenario)


def _cancel_reaches_the_device(trial: Trial) -> bool:
    trial.say("Connect the device again.")
    end = time.monotonic() + CANCEL_DELIVERY_SECONDS
    while time.monotonic() < end:
        deliver_cancellations(load_registry(registry_path(trial.settings)))
        item = trial.current()
        if item is not None and item.state is DispatchState.CANCELLED:
            return True
        time.sleep(2)
    return False


def _outcome(scenario: str, trial: Trial) -> list[Check]:
    states = {"states": list(trial.seen), "failure": trial.code}
    if scenario == "restart":
        return [check("device_loss_was_noticed", "WAITING_DEVICE" in trial.seen, "DEVICE_LOSS_NOT_SEEN", **states),
                check("restart_is_reported_as_interrupted", trial.code == "JOB_INTERRUPTED:NODE_RESTARTED",
                      "DEVICE_OUTCOME_NOT_DEFINITE", **states)]
    if scenario == "cancel":
        noticed = check("device_loss_was_noticed", "WAITING_DEVICE" in trial.seen, "DEVICE_LOSS_NOT_SEEN", **states)
        told = trial.cancel.is_set() and _cancel_reaches_the_device(trial)
        return [noticed, check("cancellation_reached_the_device", told, "DEVICE_NOT_TOLD")]
    found = [check("work_succeeded_with_a_receipt", trial.receipt is not None, "DEVICE_WORK_FAILED",
                   receipt_hash=trial.receipt, **states)]
    if scenario == "cut":
        found.append(check("connection_loss_was_noticed", "WAITING_DEVICE" in trial.seen, "DEVICE_LOSS_NOT_SEEN"))
    return found


def _standing(settings: Settings, work: DeviceWork) -> Callable[[], Standing]:
    """The owner starts this script for one device and one fixed public text: that is the approval, and it names the
    device as it is registered at the start. The registry and the owner's rule are still read again before each call."""
    name = named(device(load_registry(registry_path(settings)), work.node_id))
    given = Standing(work.classification, ApprovedDevices(TargetMode.DEVICE_ONLY, frozenset({name} if name else ())))
    return lambda: given


def _before(settings: Settings, node: NodeRegistration, project: str) -> list[Check]:
    _node, probe = check_device(settings, node.node_id)
    other = DeviceWork(f"acceptance-refusal-{uuid.uuid4()}", node.node_id, project, DataClassification.RESTRICTED, 30)
    refused = ""
    try:
        DeviceChatProvider(settings, other, standing=_standing(settings, other), wait=False).run("must not be sent")
    except DeviceCallFailed as exc:
        refused = exc.code
    return [check("device_proved_its_identity", probe.get("state") in {"ONLINE", "BUSY"}, "DEVICE_NOT_VERIFIED"),
            check("connection_is_encrypted", node.endpoint.startswith("https://"), "NODE_TRANSPORT_NOT_ENCRYPTED"),
            check("restricted_text_is_not_sent", refused == LEVEL_REFUSED, "CLASSIFICATION_NOT_ENFORCED")]


def accept(settings: Settings, scenario: str, project: str, node_id: str, say: Callable[[str], None]) -> Finding:
    node = device(load_registry(registry_path(settings)), node_id)
    here = is_loopback_host(urlsplit(node.endpoint).hostname or "")
    checks = _before(settings, node, project)
    trial = Trial(settings, DeviceWork(f"acceptance-{uuid.uuid4()}", node_id, project, DataClassification.PUBLIC,
                                       WORK_SECONDS), say)
    trial.follow(scenario)
    item = trial.current()
    return Finding(tuple([*checks, *_outcome(scenario, trial)]), (SAME_COMPUTER,) if here else (),
                   {"node_id": node_id, "model_id": None if item is None else item.model_id, "scenario": scenario},
                   limits=("The device path only: goal, plan and approval are checked on the page (see the runbook).",
                           "PADOS cannot tell two network addresses of one computer apart: the owner states that it is another one."))


def _settings(home: str | None) -> Settings:
    if home is not None:
        from pados.install.envfile import bootstrap

        bootstrap(Path(home))
    return get_settings()


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, say: Callable[[str], None] = print) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("--project", required=True, type=lambda value: str(uuid.UUID(value)))
    parser.add_argument("--device", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--home", default=None, help="an installation; without it the PADOS_* environment is used")
    args = parser.parse_args(argv)
    started, finding, missing = datetime.now(UTC), None, ()
    try:
        finding = accept(settings or _settings(args.home), args.scenario, args.project, args.device, say)
    except DeviceError as exc:
        missing = (exc.code,)
    document = evidence("SECOND_COMPUTER", started, datetime.now(UTC), finding, missing)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"device-{args.scenario}.json"
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    say(f"{document['result']}  {path}")
    return EXIT_CODES[document["result"]] if finding is not None else EXIT_CODES[NOT_CONFIGURED]


if __name__ == "__main__":
    sys.exit(main())
