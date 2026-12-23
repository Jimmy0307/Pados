# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from pados.compute_node.line_stream import CancelToken
from pados.runtime_plane.reservations import Demand, Limits, ReservationBook, ReservationRefused


def demand(provider: str = "a", **change: object) -> Demand:
    values: dict[str, object] = {"provider_id": provider, "model": f"m-{provider}", "purpose": "TEST",
                                 "hold_seconds": 30.0, **change}
    return Demand(**values)  # type: ignore[arg-type]


def book(tmp_path: Path, **change: object) -> ReservationBook:
    limits = Limits(**{"wait_seconds": 0.5, **change})  # type: ignore[arg-type]
    return ReservationBook(tmp_path / "r.json", limits)


def refused(subject: ReservationBook, wanted: Demand, code: str, cancel: CancelToken | None = None) -> None:
    with pytest.raises(ReservationRefused, match=f"^{code}$"), subject.reserve(wanted, cancel):
        pytest.fail("must not start")


def test_one_call_per_gpu_and_the_place_is_given_back(tmp_path: Path) -> None:
    subject = book(tmp_path)
    with subject.reserve(demand("a")):
        refused(subject, demand("b"), "MODEL_QUEUE_TIMEOUT")
        with subject.reserve(demand("remote", gpu=None)):
            assert len(subject.snapshot()) == 2
    assert subject.snapshot() == ()
    with pytest.raises(RuntimeError), subject.reserve(demand()):
        raise RuntimeError("the call failed")
    assert subject.snapshot() == ()


def test_provider_limit_and_loading_memory(tmp_path: Path) -> None:
    subject = book(tmp_path, per_gpu=3)
    with subject.reserve(demand("a", per_provider=2, memory_mib=5000, free_mib=8000)):
        with subject.reserve(demand("a", per_provider=2, free_mib=8000)):
            refused(subject, demand("a", per_provider=2), "MODEL_QUEUE_TIMEOUT")
        refused(subject, demand("b", memory_mib=5000, free_mib=8000), "MODEL_QUEUE_TIMEOUT")
        with subject.reserve(demand("c", memory_mib=2000, free_mib=8000)):
            pass


def test_the_queue_is_bounded_and_can_be_left(tmp_path: Path) -> None:
    subject = book(tmp_path, queue_length=1, wait_seconds=20.0)
    cancel = CancelToken()
    with subject.reserve(demand()):
        waiter = threading.Thread(target=refused, args=(subject, demand("b"), "CANCELLED", cancel))
        waiter.start()
        while not any(t.state == "WAITING" for t in subject.snapshot()):
            time.sleep(0.02)
        refused(subject, demand("c"), "MODEL_QUEUE_FULL")
        cancel.cancel()
        waiter.join(5)
        assert not waiter.is_alive() and len(subject.snapshot()) == 1


def test_first_come_first_served(tmp_path: Path) -> None:
    subject = book(tmp_path, wait_seconds=20.0)
    order: list[str] = []

    def call(name: str) -> None:
        with subject.reserve(demand(name)):
            order.append(name)

    threads = []
    with subject.reserve(demand("first")):
        for index, name in enumerate(("b", "c", "d"), start=1):
            threads.append(threading.Thread(target=call, args=(name,)))
            threads[-1].start()
            while sum(t.state == "WAITING" for t in subject.snapshot()) < index:
                time.sleep(0.02)
    for thread in threads:
        thread.join(10)
    assert order == ["b", "c", "d"]


def test_a_crashed_process_loses_its_reservation(tmp_path: Path) -> None:
    code = ("import os, sys; from pathlib import Path\n"
            "from pados.runtime_plane.reservations import Demand, ReservationBook\n"
            "with ReservationBook(Path(sys.argv[1])).reserve(Demand('a', 'm', 'TEST', 600.0)):\n"
            "    print('held', flush=True); sys.stdin.read(1); os._exit(3)\n")
    subject = book(tmp_path)
    with subprocess.Popen([sys.executable, "-c", code, str(subject.path)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as child:
        assert child.stdout is not None and child.stdout.readline().strip() == "held"
        refused(subject, demand("b"), "MODEL_QUEUE_TIMEOUT")
        child.communicate("x")
    with subject.reserve(demand("b")) as ticket:
        assert [t.ticket_id for t in subject.snapshot()] == [ticket.ticket_id]


def test_a_lease_ends_a_hung_owner(tmp_path: Path) -> None:
    now = [1000.0]
    subject = ReservationBook(tmp_path / "r.json", clock=lambda: now[0])
    with subject.reserve(demand(hold_seconds=10.0)):
        assert len(subject.snapshot()) == 1
        now[0] += 71
        assert subject.snapshot() == ()


def test_exclusive_mode_and_a_damaged_file_refuse(tmp_path: Path) -> None:
    refused(ReservationBook(tmp_path / "r.json", exclusive=lambda: True), demand(), "EXCLUSIVE_SESSION_ACTIVE")
    (tmp_path / "r.json").write_text("{}", encoding="utf-8")
    refused(book(tmp_path), demand(), "RESERVATION_STORE_UNREADABLE")
