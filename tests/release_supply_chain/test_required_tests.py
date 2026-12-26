# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import re
from pathlib import Path

from scripts.release import required_tests

ROOT = Path(__file__).resolve().parents[2]
CASE = '<testcase classname="tests.a.test_x" name="one">{}</testcase>'


def _report(*cases: str) -> str:
    return f"<testsuites><testsuite>{''.join(cases)}</testsuite></testsuites>"


def test_a_skipped_or_missing_test_is_a_failure() -> None:
    assert required_tests.problems(_report(CASE.format("")), ["tests/a/test_x.py"]) == []
    skipped = required_tests.problems(_report(CASE.format('<skipped message="no NSIS"/>')), ["tests/a/test_x.py"])
    assert skipped == ["NOT_RUN tests.a.test_x::one: no NSIS", "NO_TESTS tests/a/test_x.py"]
    assert required_tests.problems(_report(CASE.format("")), ["tests/a/test_y.py"]) == ["NO_TESTS tests/a/test_y.py"]
    assert required_tests.problems(_report(CASE.format("")), ["tests/a/test_x.py=1"]) == []
    assert required_tests.problems(_report(CASE.format("")), ["tests/a/test_x.py=2"]) == ["TOO_FEW_TESTS tests/a/test_x.py: 1 of 2"]


def test_the_windows_job_has_the_tools_before_the_tests_and_counts_them() -> None:
    """On a clean runner NSIS and the private PostgreSQL were not there yet, and all tests of the setup were skipped silently."""
    job = (ROOT / ".github" / "workflows" / "packaging.yml").read_text(encoding="utf-8")
    steps = [job.index(text) for text in ("build_postgres.py", "build_installer.py --fetch", "build_launcher.py", "--junitxml=installer-tests.xml",
                                          "required_tests.py installer-tests.xml", "build_installer.py --packages")]
    assert steps == sorted(steps)
    tests = re.findall(r"INSTALLER_TESTS: >-\n((?: +tests/\S+\n)+)", job)[0].split()
    windows = {f"tests/release_supply_chain/{path.name}" for path in Path(__file__).parent.glob("test_windows_*.py")}
    assert windows <= set(tests) and all((ROOT / name).is_file() for name in tests)
    left_out = re.findall(r"--(?:ignore|deselect)\S*?=(\S+)", job)
    assert left_out and set(left_out) <= set(tests), "what an earlier step leaves out must run here"
    evidence = job.index("name: Keep the evidence of the acceptance")
    assert "if: always()" in job[evidence:evidence + 200]
    logs = job.index("name: Keep the logs of a failed acceptance")
    folder = "logs of the failure"  # the one that the acceptance run makes
    assert "if: failure()" in job[logs:logs + 200] and "runner.temp }}/standard-account/" in job[logs:logs + 500]
    acceptance = ROOT / "packages" / "installer" / "acceptance"
    account, inside, run = ((acceptance / name).read_text(encoding="utf-8")
                            for name in ("hosted_as_standard_account.ps1", "hosted_run.ps1", "run.py"))
    assert "run: ./packages/installer/acceptance/hosted_as_standard_account.ps1" in job
    assert "hosted_as_standard_account.ps1 -What database" in job and "required_tests.py database-tests.xml tests/install/test_local" in job
    assert all(name in inside for name in ("test_local_postgres.py", "test_update_safety.py", "test_carried_names.py", "test_moved_home.py")), "no test of the database as an administrator"
    assert "$env:RUNNER_TEMP 'standard-account'" in account and "'hosted_run.ps1'" in account and "exit [int]" in account
    assert "'^\\d+$') { throw" in account, "an empty file is no success"
    assert "run.py --hosted " in inside and "check(not self.hosted" in run, "what cannot be tried there is a failure there"
    assert 'Remove-Item "env:' not in inside, "it does not find a variable without a value, and the hosted Windows has some"
    assert "acceptance\\run.py" in inside and f'Copy-Item "$work\\{folder}" "$Out\\logs"' in inside
    assert f'self.work / "{folder}"' in run
