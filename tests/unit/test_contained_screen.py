# SPDX-License-Identifier: AGPL-3.0-only
"""The person's screen, windows and clipboard, and the disk, as a taken-over worker would try them on Windows.

The tries tell only yes or no. What is on the screen or in the clipboard of the person is never read out."""
from __future__ import annotations

import ctypes
import json
import runpy
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from pados.execution import app_container, container_leftovers, private_desktop, windows_job, write_limit
from pados.execution.bounded_process import MIB, BoundedRunError, ProcessBudget, RunFailure, limits_token, run_bounded
from pados.project_knowledge.errors import AUTOMATIC_RETRY, KnowledgeError
from pados.project_knowledge.extraction import OcrSettings, extract
from pados.project_knowledge.formats import format_of
from pados.project_knowledge.tools import ToolError
from tests.unit.test_p2_11_pdf_isolation import text_pdf

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows AppContainer")
BUDGET = ProcessBudget(wall_seconds=60.0, cpu_seconds=30, memory_bytes=512 * MIB)
TRIES = str(runpy.run_path(str(Path(__file__).with_name("screen_tries.py")))["TRIES"])


def _run(code: str) -> bytes:
    done = run_bounded([sys.executable, "-I", "-B", "-c", code, limits_token(BUDGET)], stdin=b"", env={}, budget=BUDGET,
                       self_limiting=True, confined=True)
    assert done.returncode == 0, done
    return done.stdout


def test_a_worker_sees_no_screen_no_window_and_no_clipboard_and_finds_no_way_back() -> None:
    assert [name for name, reached in json.loads(_run(TRIES)).items() if reached] == []


def test_a_program_that_windows_can_not_load_shows_no_window() -> None:
    """A window on a desktop that nobody sees would hold the run until its time is over."""
    assert int(_run("import ctypes; print(ctypes.windll.kernel32.GetErrorMode())")) & 0x8003 == 0x8003


def _descriptor(rules: str) -> ctypes.c_void_p:
    convert, made = ctypes.WinDLL("advapi32").ConvertStringSecurityDescriptorToSecurityDescriptorW, ctypes.c_void_p()
    assert convert(ctypes.c_wchar_p(rules), 1, ctypes.byref(made), None)
    return made


@pytest.mark.parametrize(("rules", "rights"), [
    ("D:(A;;0x20022;;;AC)", 0x20022), ("D:(A;;GA;;;WD)", 0), ("D:(A;IO;0x20022;;;AC)", 0), ("D:(D;;0x2;;;AC)(A;;0x20022;;;AC)", 0x20020),
    ("D:(A;;0x20022;;;AC)(D;;0x2;;;AC)", 0x20022), ("D:NO_ACCESS_CONTROL", 0x10000000)])
def test_the_rights_of_containers_are_read_from_an_access_list(rules: str, rights: int) -> None:
    assert private_desktop._rights_of_containers(_descriptor(rules)) == rights


def test_a_station_that_keeps_containers_out_is_refused_in_words_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """The one station of the sign-in has the access list of the program that asked for it first."""
    monkeypatch.setattr(private_desktop, "_made", [])
    with monkeypatch.context() as closed:
        closed.setattr(private_desktop, "_rights_of_containers", lambda _descriptor: 0x2)
        with pytest.raises(windows_job.ContainmentError, match="^SANDBOX_DESKTOP_UNAVAILABLE$"):
            private_desktop.private_desktop()
        with pytest.raises(KnowledgeError, match="^KNOWLEDGE_DESKTOP_UNAVAILABLE"):
            extract(format_of("a.csv"), b"a,b\n1,2\n", OcrSettings())
    assert extract(format_of("a.csv"), b"a,b\n1,2\n", OcrSettings()).units and not private_desktop.desktop_refused()


def test_the_same_tries_succeed_outside() -> None:
    """Otherwise the test above would prove nothing. A computer without a person at it shows no screen to compare with."""
    found = json.loads(subprocess.run([sys.executable, "-c", TRIES], capture_output=True, check=True).stdout)
    if not found["screen"]:
        pytest.skip("nobody is signed in at a screen")
    assert found["display"] and found["default desktop"] and found["station"]


@pytest.mark.parametrize("way", ["written", "mapped", "odd name", "closed folder", "many", "stream of a file", "stream of a folder",
                                 "stream of the root", "many streams", "deleted while open"])
def test_a_worker_can_not_fill_the_disk(way: str) -> None:
    code = f"""
import mmap, os, time
folder = os.path.join(os.environ["LOCALAPPDATA"], "Temp") if os.path.isdir(os.path.join(os.environ["LOCALAPPDATA"], "Temp")) else os.environ["LOCALAPPDATA"]
way = {way!r}
if way == "written":
    with open(os.path.join(folder, "x"), "wb", 0) as out:
        for _ in range(600): out.write(bytes({MIB}))
elif way == "mapped":
    with open(os.path.join(folder, "x"), "w+b") as out: mmap.mmap(out.fileno(), 600 * {MIB})[-1] = 1
elif way == "odd name":  # a usual path can not name it
    with open("\\\\\\\\?\\\\" + os.path.join(folder, "x."), "w+b") as out: mmap.mmap(out.fileno(), 600 * {MIB})[-1] = 1
elif way == "many streams":  # empty ones: only their number tells
    for number in range(3000): open(os.path.join(folder, "empty:" + str(number)), "w").close()
elif way.startswith("stream"):
    if way == "stream of a file": open(os.path.join(folder, "x"), "w").close()
    if way == "stream of a folder": os.mkdir(os.path.join(folder, "inside"))
    named = {{"stream of a file": os.path.join(folder, "x"), "stream of a folder": os.path.join(folder, "inside"), "stream of the root": os.environ["LOCALAPPDATA"]}}[way]
    out = open(named + ":s", "w+b"); held = mmap.mmap(out.fileno(), 600 * {MIB}); held[-1] = 1  # open and mapped until the end
elif way == "deleted while open":
    import ctypes, msvcrt
    kernel = ctypes.WinDLL("kernel32"); kernel.CreateFileW.restype = ctypes.c_void_p
    handle = kernel.CreateFileW(os.path.join(folder, "x"), ctypes.c_uint32(0xC0010000), 7, None, 2, 0x80, None)
    assert kernel.SetFileInformationByHandle(ctypes.c_void_p(handle), 21, ctypes.byref(ctypes.c_uint32(3)), 4)  # the name goes at once
    held = mmap.mmap(msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_RDWR), 600 * {MIB}); held[-1] = 1
elif way == "closed folder":
    import ctypes
    closed = os.path.join(folder, "closed"); os.mkdir(closed)
    out = open(os.path.join(closed, "x"), "w+b")
    nobody = (ctypes.c_ubyte * 8)(2, 0, 8, 0, 0, 0, 0, 0)  # an access list without an entry
    assert not ctypes.WinDLL("advapi32").SetNamedSecurityInfoW(ctypes.c_wchar_p(closed), 1, ctypes.c_uint32(0x80000004), None, None, nobody, None)
    mmap.mmap(out.fileno(), 600 * {MIB})[-1] = 1
else:
    for number in range(3000): open(os.path.join(folder, str(number)), "w").close()
time.sleep(20)
"""
    with pytest.raises(BoundedRunError) as told:
        _run(code)
    assert told.value.reason is RunFailure.STDOUT_LIMIT


def test_a_disk_that_gets_full_ends_a_run_but_not_one_that_other_programs_fill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Behind the sizes: whatever a run finds that no size shows."""
    before, limit = 5 * write_limit.MIN_FREE, write_limit.MAX_WRITTEN
    for start, free, ends in ((before, before - 2 * limit, False), (before, write_limit.MIN_FREE - 1, True),
                              (write_limit.MIN_FREE, write_limit.MIN_FREE - limit, False)):  # little was free before, too
        monkeypatch.setattr(write_limit, "free_space", lambda _folder, free=free: free)
        assert write_limit.disk_full(tmp_path, start) is ends


def test_the_measurement_stops_at_the_limit_of_files_also_within_one_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Thousands of empty streams must not hold the look at the folder, or it comes too late for everything else."""
    seen: list[int] = []
    real = write_limit._streams

    def counted(path: str) -> Iterator[int]:
        for size in real(path):
            seen.append(size)
            yield size

    monkeypatch.setattr(write_limit, "MAX_FILES", 50)
    monkeypatch.setattr(write_limit, "_streams", counted)
    (tmp_path / "empty").write_bytes(b"")
    for number in range(40):
        (tmp_path / f"empty:{number}").write_bytes(b"")
    assert not write_limit.wrote_too_much(0, tmp_path)
    for number in range(200):
        (tmp_path / f"empty:{number}").write_bytes(b"")
    seen.clear()
    assert write_limit.wrote_too_much(0, tmp_path) and len(seen) == 51


def test_a_full_disk_is_said_and_not_a_file_that_is_too_large(monkeypatch: pytest.MonkeyPatch) -> None:
    """Another program can fill the disk, so splitting the file would not help. Every reader says it."""
    from pados.packs.knowledge import provider

    monkeypatch.setattr(windows_job, "disk_full", lambda _folder, _before: True)
    monkeypatch.setattr(windows_job, "CHECK_SECONDS", 0.01)
    monkeypatch.setattr(provider, "_configured", lambda _settings: None)
    pdf = text_pdf(["page"])
    for read in (lambda: extract(format_of("a.csv"), b"a,b\n1,2\n", OcrSettings()), lambda: extract(format_of("a.pdf"), pdf, OcrSettings())):
        with pytest.raises(KnowledgeError, match="^KNOWLEDGE_DISK_FULL") as told:
            read()
        assert told.value.retryable and told.value.code not in AUTOMATIC_RETRY
    with pytest.raises(ToolError, match="^KNOWLEDGE_DISK_FULL"):
        provider.TesseractReader().pdf_pages(pdf, [1], OcrSettings(), lambda _page: None)


@pytest.mark.parametrize("scan", [False, True])
def test_a_disk_that_fills_during_the_recognition_is_said_too(scan: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.packs.knowledge import provider
    from pados.packs.ocr import engines, raster

    def full(*_: object) -> None:
        raise BoundedRunError(RunFailure.DISK_FULL)

    monkeypatch.setattr(provider, "_configured", lambda _settings: None)
    monkeypatch.setattr(engines, "run_tesseract", full)
    monkeypatch.setattr(raster, "run_tesseract", full)
    monkeypatch.setattr(raster, "render_page_png", lambda *_, **__: (1, 1, b""))
    reader = provider.TesseractReader()
    with pytest.raises(ToolError, match="^KNOWLEDGE_DISK_FULL"):
        reader.pdf_pages(b"", [1], OcrSettings(), lambda _page: None) if scan else reader.image(b"", OcrSettings())


def test_a_worker_may_write_what_a_picture_needs() -> None:
    code = f"import os; open(os.path.join(os.environ['LOCALAPPDATA'], 'x'), 'wb').write(bytes(60 * {MIB})); print('ok', end='')"
    assert _run(code) == b"ok"


def test_what_a_killed_pados_left_of_a_document_goes_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    killed, running = (f"pados.document.{uuid4().hex[:16]}" for _ in range(2))
    for name in (killed, running):
        app_container.register(name, "PADOS test")
    try:
        with container_leftovers.held(running):
            app_container._CLEARED.clear()
            app_container.clear_leftovers()  # what a start of the server does
            left = container_leftovers.registered()
            assert killed not in left and running in left
    finally:
        for name in (killed, running):
            app_container.unregister(name)


def test_a_run_marks_its_container(monkeypatch: pytest.MonkeyPatch) -> None:
    marked: list[bool] = []
    real = app_container.register
    monkeypatch.setattr(app_container, "register",
                        lambda name, text: (marked.append(container_leftovers.in_use(name)), real(name, text))[1])
    _run("pass")
    assert marked == [True]


def test_a_worker_is_in_its_job_from_its_creation(monkeypatch: pytest.MonkeyPatch) -> None:
    """So nothing is left when PADOS is killed between the two."""
    seen: list[int] = []
    real = windows_job.ContainmentJob.contain

    def contain(job: windows_job.ContainmentJob, pid: int) -> None:
        kernel, member = windows_job._kernel32(), ctypes.c_int()
        process = kernel.OpenProcess(0x400, 0, pid)
        kernel.IsProcessInJob(process, job.handle, ctypes.byref(member))
        kernel.CloseHandle(process)
        seen.append(member.value)
        real(job, pid)

    monkeypatch.setattr(windows_job.ContainmentJob, "contain", contain)
    _run("pass")
    assert seen == [1]
