# SPDX-License-Identifier: AGPL-3.0-only
"""The bounded server logs: size, count, open handles, redaction, and that nothing else is removed."""
from __future__ import annotations

import io
import logging
import subprocess
import sys
from pathlib import Path

import pytest

from pados.config import Settings
from pados.logging_config import configure_logging, get_logger
from pados.operability import logfiles
from pados.operability.log_settings import legacy_logs, log_policy, log_status, server_log
from pados.operability.logfiles import LogPolicy, SegmentWriter, captured_output, segments

SMALL = 64 * 1024
LINE = "x" * 1023 + "\n"


def _policy(root: Path, files: int = 3) -> LogPolicy:
    return LogPolicy(root, SMALL, files)


def _fill(writer: SegmentWriter, count: int) -> None:
    for _ in range(count * 64):
        writer.write(LINE)


def test_size_and_count_stay_bounded_and_the_newest_lines_stay(tmp_path: Path) -> None:
    writer = SegmentWriter("api", _policy(tmp_path))
    _fill(writer, 7)
    writer.write("the last line\n")
    found = segments(tmp_path)
    assert [item.number for item in found] == [6, 7, 8] and all(item.size <= SMALL for item in found)
    assert found[-1].path.read_text(encoding="utf-8") == "the last line\n"
    writer.close()


def test_a_segment_that_is_open_elsewhere_delays_only_its_own_removal(tmp_path: Path) -> None:
    writer = SegmentWriter("api", _policy(tmp_path))
    _fill(writer, 1)
    with segments(tmp_path)[0].path.open("rb") as reader:
        _fill(writer, 5)
        assert len(reader.read()) == SMALL and writer.lost_lines == 0
    _fill(writer, 1)
    assert len(segments(tmp_path)) == 3
    writer.close()


def test_nothing_but_own_segments_is_removed(tmp_path: Path) -> None:
    kept = ["api-20261101.out.log", "pados-serve.err.log", "pados-web.000001.log", "pados-api.log", "evidence.json",
            "pados-api.000001.log.bak"]
    for name in kept:
        (tmp_path / name).write_text("user data", encoding="utf-8")
    writer = SegmentWriter("api", _policy(tmp_path))
    _fill(writer, 9)
    writer.close()
    assert all((tmp_path / name).read_text(encoding="utf-8") == "user data" for name in kept)
    assert [path.name for path in legacy_logs(tmp_path)] == ["api-20261101.out.log", "pados-serve.err.log"]


def test_two_servers_of_one_kind_use_different_segments(tmp_path: Path) -> None:
    one, two = SegmentWriter("api", _policy(tmp_path)), SegmentWriter("api", _policy(tmp_path))
    for writer, text in ((one, "one\n"), (two, "two\n"), (one, "one\n")):
        writer.write(text)
    one.close()
    two.close()
    assert [item.path.read_text(encoding="utf-8") for item in segments(tmp_path)] == ["one\none\n", "two\n"]


def test_a_restart_continues_the_numbers(tmp_path: Path) -> None:
    for _ in range(5):
        with captured_output("api", _policy(tmp_path)):
            sys.stdout.write("started\n")
    assert [item.number for item in segments(tmp_path)] == [3, 4, 5]


def test_an_unwritable_log_never_stops_the_server(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("", encoding="utf-8")
    writer = SegmentWriter("api", _policy(tmp_path / "file" / "logs"))
    writer.write("lost\n")
    assert writer.lost_lines == 1


def test_the_launcher_sees_the_start_and_then_a_pointer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = io.StringIO()
    monkeypatch.setattr(sys, "stderr", original)
    with captured_output("api", LogPolicy(tmp_path, 1024 * 1024, 2)):
        sys.stderr.write("PADOS_START_REFUSED\n")
        for _ in range(600):
            sys.stderr.write(LINE)
    passed = original.getvalue()
    assert passed.startswith("PADOS_START_REFUSED\n") and passed.endswith("log files]\n")
    assert len(passed) < logfiles.PASSED_THROUGH + 2048 and sys.stderr is original
    assert sum(item.size for item in segments(tmp_path)) > 600 * 1024


def test_every_way_to_log_is_captured_and_redacted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    secret = "Zq7" + "xK9mW2vB4nR8"
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    configure_logging("INFO", to_stderr=True)  # as the CLI does, before the server starts
    try:
        with captured_output("api", _policy(tmp_path)):
            get_logger("pados.test").info("call", api_key=secret, url=f"https://a:{secret}@b.test")
            try:
                raise ValueError(f"password={secret}")
            except ValueError:
                logging.getLogger("other.package").exception("failed")
            sys.stdout.write(f"Bearer {secret[:6]}")
            sys.stdout.write(f"{secret[6:]}\nunfinished token={secret}")
        text = "".join(item.path.read_text(encoding="utf-8") for item in segments(tmp_path))
    finally:
        configure_logging("INFO")
    assert secret not in text and secret not in "".join(capsys.readouterr())
    assert '"event": "call"' in text and "ValueError: password=[REDACTED]" in text and "Bearer" not in text
    assert text.endswith("unfinished token=[REDACTED]\n")


def test_a_server_that_fails_leaves_its_reason(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError), captured_output("api", _policy(tmp_path)):
        raise RuntimeError("address in use")
    assert segments(tmp_path)[0].path.read_text(encoding="utf-8") == "server ended: RuntimeError: address in use\n"


def test_a_child_program_is_bounded_too(tmp_path: Path) -> None:
    code = "import sys\nfor i in range(400): sys.stdout.write('y' * 1023 + chr(10))\nprint('end')"
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
    assert child.stdout is not None
    logfiles.pump(child.stdout, SegmentWriter("model", _policy(tmp_path))).join(30)
    assert child.wait() == 0 and len(segments(tmp_path)) == 3
    assert segments(tmp_path)[-1].path.read_text(encoding="utf-8").endswith("end\n")


def test_settings_lead_to_a_directory_and_refuse_useless_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PADOS_HOME", raising=False)
    settings = Settings(_env_file=None, PADOS_ARTIFACT_ROOT=str(tmp_path / "runtime" / "artifacts"))
    assert log_policy(settings) == LogPolicy((tmp_path / "runtime" / "logs").resolve(), 10 * 1024 * 1024, 5)
    monkeypatch.setenv("PADOS_HOME", str(tmp_path / "home"))
    assert log_policy(settings).directory == (tmp_path / "runtime" / "logs").resolve()  # a checkout, though one is installed
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "home" / "config" / "pados.env"))
    assert log_policy(settings).directory == (tmp_path / "home" / "logs").resolve()
    with server_log("api", settings):
        sys.stdout.write("hello\n")
    assert log_status(settings).segments[0].component == "api"
    with pytest.raises(ValueError):
        Settings(_env_file=None, PADOS_LOG_FILES=1)


def test_a_directory_the_owner_chose_offers_no_files_of_other_programs(tmp_path: Path) -> None:
    (tmp_path / "server-1.log").write_text("not ours", encoding="utf-8")
    assert log_status(Settings(_env_file=None, PADOS_LOG_DIR=str(tmp_path))).other_files == ()


_PLAIN = "serve()"
_TYPER = "import typer\napp = typer.Typer()\napp.command()(serve)\napp([])"  # it installs a traceback printer of its own


@pytest.mark.parametrize("call", [_PLAIN, _TYPER], ids=["plain", "typer"])
def test_the_traceback_of_a_failed_server_is_redacted_too(tmp_path: Path, call: str) -> None:
    secret = "Zq7" + "xK9mW2vB4nR8tL1p"
    program = (
        "import sys\nfrom pathlib import Path\nfrom pados.operability.logfiles import LogPolicy, captured_output\n"
        "def serve() -> None:\n"
        f"    with captured_output('api', LogPolicy(Path(sys.argv[1]), {SMALL}, 2)):\n"
        "        try:\n            raise ValueError('password=' + sys.argv[2])\n"
        "        except ValueError as cause:\n            raise RuntimeError('token=' + sys.argv[2]) from cause\n" + call)
    script = tmp_path / "program.py"
    script.write_text(program, encoding="utf-8")
    # Typer would take the arguments for its own.
    wrapped = f"import sys; sys.argv = ['x', {str(tmp_path / 'logs')!r}, {secret!r}]; exec(open({str(script)!r}).read())"
    done = subprocess.run([sys.executable, "-c", wrapped], capture_output=True, text=True, check=False)
    assert done.returncode == 1 and secret not in done.stderr + done.stdout
    assert "Traceback" in done.stderr and "in serve" in done.stderr
    assert "ValueError: password=[REDACTED]" in done.stderr and "RuntimeError: token=[REDACTED]" in done.stderr
