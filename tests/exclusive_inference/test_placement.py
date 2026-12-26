# SPDX-License-Identifier: AGPL-3.0-only
"""Where the model of an exclusive session runs, from what the server program itself says."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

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
    assert (found.place, found.layers_on_card, found.layers, found.card_mib, found.host_mib) == (ON_CARD, 29, 29, 2130, 339)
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
