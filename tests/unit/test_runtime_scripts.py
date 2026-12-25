import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _script(name: str) -> str:
    return (ROOT / "scripts" / name).read_text(encoding="utf-8")


def test_shared_runtime_helper_enforces_project_python_and_import_path() -> None:
    content = (ROOT / "scripts" / "lib" / "Initialize-PadosRuntime.ps1").read_text(
        encoding="utf-8"
    )
    assert '.venv\\Scripts\\python.exe' in content
    assert "WORKTREE_IMPORT_PATH_MISMATCH" in content
    assert "PYTHONPATH" in content
    assert "OrdinalIgnoreCase" in content


def test_mutable_and_release_scripts_use_shared_runtime_guard() -> None:
    for name in ("start.ps1", "healthcheck.ps1", "backup.ps1", "restore.ps1"):
        content = _script(name)
        assert "Initialize-PadosRuntime.ps1" in content
        assert "Assert-PadosImportPath" in content


def test_start_script_defaults_to_native_runtime() -> None:
    content = _script("start.ps1")
    assert "PADOS_RUNTIME_MODE" in content
    assert '} else { "native" }' in content
    assert "Start-Process" in content
    assert '"pados.cli.main", "serve"' in content and "uvicorn" not in content  # start-up refusals and bounded logs
    assert "docker --context default compose up -d" in content


def test_healthcheck_script_checks_api_and_doctor() -> None:
    content = _script("healthcheck.ps1")
    assert "/health" in content
    assert "doctor --json" in content
    assert "PADOS_RUNTIME_MODE" in content


def test_backup_script_uses_postgres_native_tools_for_native_mode() -> None:
    content = _script("backup.ps1")
    assert 'Get-Command "pg_dump"' in content
    assert "PGPASSWORD" in content


@pytest.mark.skipif(os.name != "nt", reason="the scripts of a Windows checkout")
@pytest.mark.parametrize(("name", "code"), [("backup.ps1", "DOCKER_BACKUP_RETIRED"), ("smoke_test.ps1", "SMOKE_TEST_NEEDS_NATIVE_MODE")])
def test_docker_mode_is_refused_before_anything_is_written_or_started(name: str, code: str, tmp_path: Path) -> None:
    """In a copy of the scripts alone: a step after the refusal would fail there in another way, or leave a file."""
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    before = sorted(tmp_path.rglob("*"))
    done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "scripts" / name)],
                          env={**os.environ, "PADOS_RUNTIME_MODE": "docker"}, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 2 and done.stderr.startswith(code + ":") and "pados backup --encrypt" in done.stderr
    assert "PADOS_DB_HOST" in done.stderr and (name != "backup.ps1" or "pg_dump on this computer" in done.stderr)
    assert done.stdout == "" and sorted(tmp_path.rglob("*")) == before


def test_no_script_writes_a_dump_through_docker_but_an_old_one_can_be_restored() -> None:
    assert not [path.name for path in (ROOT / "scripts").rglob("*.ps1") if "postgres pg_dump" in path.read_text(encoding="utf-8")]
    assert "postgres pg_restore" in _script("restore.ps1")


def test_restore_script_uses_postgres_native_tools_for_native_mode() -> None:
    content = _script("restore.ps1")
    assert 'Get-Command "dropdb"' in content
    assert 'Get-Command "createdb"' in content
    assert 'Get-Command "pg_restore"' in content
    assert "Refusing to restore over production database" in content
