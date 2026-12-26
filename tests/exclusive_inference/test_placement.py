# SPDX-License-Identifier: AGPL-3.0-only
"""Where the model of an exclusive session runs, from what the server program itself says."""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import psutil  # type: ignore[import-untyped]
import pytest

from pados.exclusive_inference import placement
from pados.exclusive_inference.placement import (
    NO_DEVICE,
    NOT_ALL_FITS,
    NOT_USED,
    NOT_WANTED,
    ON_CARD,
    PARTLY,
    PROCESSOR_ONLY,
    UNKNOWN,
    Devices,
    LoadLog,
    Placement,
    ask_devices,
    log_detail,
    own_memory,
    read_placement,
    remember,
    remembered,
)
from pados.exclusive_inference.placement_text import READY, READY_ON_PROCESSOR, explain, status_word
from pados.exclusive_inference.server_program import MAX_ANSWER_BYTES, ask_program
from pados.local_intelligence.memory_basis import constraints_of

NONE = "load_backend: loaded CPU backend\nAvailable devices:\n  (none)\n"
CUDA = "Available devices:\n  CUDA0: NVIDIA GeForce RTX 5070 Laptop GPU (8123 MiB, 7013 MiB free)\n"
# From the log of a real llama.cpp server (build 1, aa16847d7), and of the same model without a device.
FULL = """common_memory_breakdown_print: |   - CUDA0 (RTX 5070 Laptop GPU) |  8123 = 7013 + (2130 =  1050 +     896 +     184) +       -1020 |
load_tensors: offloading output layer to GPU
load_tensors: offloaded 29/29 layers to GPU
load_tensors:        CUDA0 model buffer size =  1050.43 MiB
load_tensors:    CUDA_Host model buffer size =   243.43 MiB
llama_context:  CUDA_Host  output buffer size =     0.58 MiB
llama_kv_cache:      CUDA0 KV buffer size =   896.00 MiB
sched_reserve:      CUDA0 compute buffer size =   184.04 MiB
sched_reserve:  CUDA_Host compute buffer size =    96.05 MiB"""
HOST = """load_tensors:   CPU_Mapped model buffer size =   462.96 MiB
llama_kv_cache:        CPU KV buffer size =    96.00 MiB
sched_reserve:        CPU compute buffer size =   298.50 MiB"""
SEEN = Devices(("CUDA0: card",))


def place(text: str, *, wanted: bool = True, devices: Devices = SEEN, moe: bool = False) -> Placement:
    log = LoadLog()
    for line in text.splitlines():
        log.line(line + "\n")
    return log.placement(wanted=wanted, devices=devices, moe_on_host=moe)


def test_the_real_log_of_a_model_on_the_card() -> None:
    found = place(FULL)
    assert (found.place, found.layers_on_card, found.layers, found.card_mib, found.host_mib) == (ON_CARD, 29, 29, 2130, 340)
    assert place(FULL + "\n" + FULL) == found  # a trial run before the real load is not counted twice


@pytest.mark.parametrize(("wanted", "devices", "reason"), [
    (True, Devices(()), NO_DEVICE), (True, SEEN, NOT_USED), (True, Devices(None), NOT_USED), (False, Devices(None), NOT_WANTED)])
def test_a_model_on_the_processor_says_why(wanted: bool, devices: Devices, reason: str) -> None:
    found = place(HOST, wanted=wanted, devices=devices)
    assert (found.place, found.reason, found.card_mib, found.host_mib) == (PROCESSOR_ONLY, reason, 0, 857)


def test_partly_means_layers_or_experts_outside_the_card() -> None:
    some = place(FULL.replace("29/29", "12/29"))
    assert (some.place, some.reason) == (PARTLY, NOT_ALL_FITS)
    assert place(FULL, moe=True).place == PARTLY
    assert place(FULL.replace("CUDA_Host model buffer size =   243.43", "CUDA_Host model buffer size =  9243.43")).place == PARTLY


def test_a_silent_server_is_unknown_and_not_the_card() -> None:
    assert place("server is listening").place == UNKNOWN
    assert place("server is listening", devices=Devices(())).place == PROCESSOR_ONLY


def test_words_of_the_model_file_are_no_report_of_the_server() -> None:
    """The name of a model is free text from the internet, and the server prints it."""
    forged = "CUDA0 model buffer size = 9000.0 MiB"
    for line in (f"llama_model_loader: - kv   2:  general.name str = {forged}", f"print_info: general.name     = {forged}",
                 f"0.00.886.122 I print_info: general.name = x load_tensors: {forged}", f"load_tensors: a word {forged}",
                 "print_info: general.name = offloaded 29/29 layers to GPU"):
        found = place(line + "\n" + HOST, devices=SEEN)
        assert (found.place, found.card_mib, found.layers) == (PROCESSOR_ONLY, 0, None), line


LOADED = "0.01.409.033 I srv    load_model: initializing, n_slots = 4, n_ctx_slot = 4096, kv_unified = 'true'\n"
FORGED = "load_tensors: offloaded 12/29 layers to GPU\nload_tensors: CUDA0 model buffer size = 9000.0 MiB\n"


@pytest.mark.parametrize("ready", [LOADED, "srv    load_model: initializing slots, n_slots = 1\n", "srv          init: initializing slots, n_slots = 1\n"])
def test_text_of_the_model_after_the_load_adds_nothing(ready: str) -> None:
    """The chat template is printed after the load, with its line ends."""
    assert place(HOST + "\n" + ready).place == PROCESSOR_ONLY
    for forged in (FORGED, "load_tensors: CUDA0 model buffer size = 9000.0 MiB\n"):
        found = place(HOST + "\n" + ready + "srv init: chat template, example_format: 'x\n" + forged)
        assert (found.place, found.reason, found.card_mib) == (UNKNOWN, "SERVER_DID_NOT_SAY", None)


def test_a_name_that_forges_the_end_of_the_load_is_not_believed() -> None:
    """The name is printed before the load, so a forged end can come first; the true lines after it contradict it."""
    for true in (HOST, FULL):
        assert place("print_info: general.name = x\n" + FORGED + LOADED + true + "\n" + LOADED).place == UNKNOWN


def test_a_server_without_a_device_never_has_the_model_on_the_card() -> None:
    """Even when a name with a line end in it forges a whole line of the server."""
    for text in (FULL, FULL.replace("29/29", "12/29"), "load_tensors: CUDA0 model buffer size = 9000.0 MiB\n" + HOST):
        found = place(text, devices=Devices(()))
        assert (found.place, found.reason, found.card_mib) == (PROCESSOR_ONLY, NO_DEVICE, 0)


def test_the_lines_of_a_server_that_writes_the_time_first() -> None:
    timed = "\n".join(f"0.00.967.{number:03} I {line}" for number, line in enumerate(FULL.splitlines()))
    assert place(timed) == place(FULL)


def test_without_a_word_about_layers_a_split_model_is_unknown() -> None:
    text = "load_tensors: CUDA0 model buffer size = 3000.00 MiB\nload_tensors: CPU model buffer size = 2900.00 MiB"
    assert place(text).place == UNKNOWN
    assert own_memory(place(text), 8192).refusal == "GPU_MEMORY_NOT_ATTRIBUTABLE"
    assert place(text.splitlines()[0]).place == ON_CARD  # nothing at all is outside


class Program:
    """A server program that sees the card only when it is shown its CUDA part, as the one of Ollama."""

    def __init__(self, works_with: str | None = None, code: int = 0, text: str = NONE) -> None:
        self.works_with, self.code, self.text, self.calls = works_with, code, text, []

    def __call__(self, argv: list[str], *, env: dict[str, str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        self.calls.append((argv[1:], env, options))
        part = env.get("GGML_BACKEND_PATH")
        good = self.works_with is not None and part is not None and Path(part).parent.name == self.works_with \
            and env[placement._SEARCH].startswith(str(Path(part).parent))
        return subprocess.CompletedProcess(argv, self.code, (CUDA if good else self.text).encode())


@pytest.fixture
def program(tmp_path: Path) -> Path:
    folder = tmp_path / "ollama"
    for name in ("cuda_v12", "cuda_v13", "cuda_v9", "vulkan", "other_cuda_v14"):
        (folder / name).mkdir(parents=True)
        (folder / name / placement._LIBRARY).write_bytes(b"x")
    (folder / "llama-server").write_bytes(b"x")
    return folder / "llama-server"


def test_a_server_that_misses_only_its_own_cuda_folder_is_shown_it(program: Path) -> None:
    run = Program("cuda_v12")
    found = ask_devices(program, {"Path": "before"}, run)
    assert found.part == "cuda_v12" and found.names == ("CUDA0: NVIDIA GeForce RTX 5070 Laptop GPU",)
    tried = [Path(env["GGML_BACKEND_PATH"]).parent.name for _, env, _ in run.calls if "GGML_BACKEND_PATH" in env]
    assert tried == ["cuda_v13", "cuda_v12"]  # the newest first, and nothing outside this pattern
    if placement._SEARCH == "PATH":
        assert "Path" not in run.calls[-1][1] and run.calls[-1][1]["PATH"].endswith("before")
    assert all(options["timeout"] and argv == ["--list-devices"] for argv, _, options in run.calls)


def test_no_part_that_works_means_no_device_and_nothing_is_added(program: Path) -> None:
    assert ask_devices(program, {}, Program()) == Devices(())


def test_a_server_that_sees_its_card_is_left_alone(program: Path) -> None:
    run = Program(text=CUDA)
    assert ask_devices(program, {}, run).part is None and len(run.calls) == 1


@pytest.mark.parametrize("run", [Program(code=1), Program(text="unknown option")])
def test_a_program_that_can_not_be_asked_is_not_a_program_without_a_card(program: Path, run: Program) -> None:
    assert ask_devices(program, {}, run) == Devices(None)


def _script(tmp_path: Path, text: str) -> list[str]:
    (tmp_path / "program.py").write_text(text, encoding="utf-8")
    return [sys.executable, str(tmp_path / "program.py")]


def test_the_time_limit_ends_the_whole_tree(tmp_path: Path) -> None:
    """A child of the program holds the output open: programs of the person are paused while this is asked."""
    argv = _script(tmp_path, "import subprocess, sys, time\n"
                   "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                   f"open({str(tmp_path / 'pid')!r}, 'w').write(str(child.pid))\ntime.sleep(60)\n")
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        ask_program(argv, env=dict(os.environ), timeout=3)
    assert time.monotonic() - started < 7
    _is_gone(int((tmp_path / "pid").read_text()))


def test_a_child_left_behind_does_not_hold_the_answer(tmp_path: Path) -> None:
    argv = _script(tmp_path, "import subprocess, sys\n"
                   "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                   f"open({str(tmp_path / 'pid')!r}, 'w').write(str(child.pid))\nprint('answer', flush=True)\n")
    started = time.monotonic()
    done = ask_program(argv, env=dict(os.environ), timeout=30)
    assert done.returncode == 0 and done.stdout.strip() == b"answer" and time.monotonic() - started < 15
    _is_gone(int((tmp_path / "pid").read_text()))


def _is_gone(pid: int) -> None:
    until = time.monotonic() + 5
    with contextlib.suppress(psutil.NoSuchProcess):
        while psutil.Process(pid).status() != psutil.STATUS_ZOMBIE:
            assert time.monotonic() < until, "a process of the program is left"
            time.sleep(0.05)


def test_a_program_that_prints_without_end_is_ended(tmp_path: Path) -> None:
    argv = _script(tmp_path, "while True: print('x' * 1000)\n")
    started = time.monotonic()
    with pytest.raises(subprocess.SubprocessError):
        ask_program(argv, env=dict(os.environ), timeout=60)
    assert time.monotonic() - started < 20 and MAX_ANSWER_BYTES <= 2**20


def test_a_program_that_can_not_start_is_said(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        ask_program([str(tmp_path / "missing")], env={}, timeout=5)


def test_a_link_to_another_folder_is_not_the_programs_own_part(program: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / placement._LIBRARY).write_bytes(b"x")
    try:
        (program.parent / "cuda_v99").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("this account may not make links")
    assert "cuda_v99" not in [item.name for item in placement._own_parts(program.parent)]


def test_more_detail_is_asked_for_only_where_it_does_not_write_down_questions() -> None:
    new = " - 4: trace (more info)\n - 5: debug\n (env: LLAMA_ARG_LOG_VERBOSITY)"
    assert log_detail(Path("server"), {}, Program(text=new)) == {"LLAMA_ARG_LOG_VERBOSITY": "4"}
    assert log_detail(Path("server"), {}, Program(text="--verbosity N (env: LLAMA_ARG_LOG_VERBOSITY)")) == {}


def test_the_page_gets_the_last_answer_of_exactly_this_program(program: Path, tmp_path: Path) -> None:
    store = tmp_path / "store"
    assert remembered(store, program) == Devices(None)
    remember(store, program, Devices((), part=None))
    assert remembered(store, program).names == ()
    program.write_bytes(b"another version")
    assert remembered(store, program) == Devices(None)


def test_the_session_knows_the_memory_of_its_own_model() -> None:
    card = Placement(ON_CARD, "SERVER_REPORTED", 29, 29, 2130, 340, card_growth_mib=3376, projector_mib=780)
    found = own_memory(card, 8192)
    assert (found.card_mib, found.reported_card_mib, found.spread_mib) == (3376, 2910, 0)
    moved = own_memory(Placement(ON_CARD, "x", 1, 1, 2000, 100, card_growth_mib=5000), 8192)
    partly = own_memory(Placement(PARTLY, "x", 1, 2, 2000, 2000, card_growth_mib=2300), 8192)
    assert "GPU_PARTIAL_OFFLOAD" in [item.code for item in constraints_of(partly)]
    assert (moved.card_mib, moved.spread_mib) == (5000, 3000)  # 3000 MiB can not be the driver
    for growth in (-1000, 1900):  # another program gave memory back during the load: what is left is not of this model
        lower = own_memory(Placement(ON_CARD, "x", 1, 1, 2000, 100, card_growth_mib=growth), 8192)
        assert lower.refusal == "GPU_MEMORY_BASE_MOVED"
    assert own_memory(Placement(ON_CARD, "x", 1, 1, 2000, 100, card_growth_mib=1940), 8192).refusal is None  # it moves by itself
    assert own_memory(Placement(PROCESSOR_ONLY, NO_DEVICE, None, None, 0, 857, 344), 8192).card_mib == 0
    for unknown in (None, Placement(UNKNOWN, "x")):
        assert own_memory(unknown, 8192).refusal == "GPU_MEMORY_NOT_ATTRIBUTABLE"


def test_records_of_other_versions_stay_readable() -> None:
    found = Placement(ON_CARD, "x", 1, 2, 3, 4)
    assert read_placement(found.as_dict()) == found and read_placement(None) is None and read_placement({"new": 1}) is None


def test_every_place_and_reason_is_said_in_both_languages() -> None:
    for name in (ON_CARD, PARTLY, PROCESSOR_ONLY, UNKNOWN):
        english, chinese = explain(Placement(name, NO_DEVICE))
        assert english.isascii() and not chinese.isascii()
    for reason in (NO_DEVICE, NOT_USED, NOT_WANTED, NOT_ALL_FITS):
        assert "Reason:" in explain(Placement(PROCESSOR_ONLY, reason))[0]
    assert status_word(Placement(PROCESSOR_ONLY, NO_DEVICE), planned_for_card=True) == READY_ON_PROCESSOR
    assert status_word(Placement(PROCESSOR_ONLY, NOT_WANTED), planned_for_card=False) == READY
