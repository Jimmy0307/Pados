param()

$ErrorActionPreference = "Stop"
if ($env:PADOS_RUNTIME_MODE -eq "docker") {
  # Before anything is started: the backup step has no docker mode (scripts/backup.ps1).
  [Console]::Error.WriteLine("SMOKE_TEST_NEEDS_NATIVE_MODE: backup.ps1 saves nothing in docker mode (DOCKER_BACKUP_RETIRED), so this test cannot finish. Use PADOS_RUNTIME_MODE=native; it reaches a PostgreSQL in a container by PADOS_DB_HOST and PADOS_DB_PORT. Backup by hand: pados backup --encrypt")
  exit 2
}
$Root = Resolve-Path "$PSScriptRoot\.."
. (Join-Path $PSScriptRoot "lib\Initialize-PadosRuntime.ps1")
Push-Location $Root
try {
  $Python = Initialize-PadosRuntime -ProjectRoot $Root
  Assert-PadosImportPath -Python $Python -ProjectRoot $Root
  & ".\scripts\start.ps1"
  $Revision = & $Python -c "from pados.config import get_settings; print(get_settings().operational_revision)"
  & $Python -m alembic upgrade $Revision
  if ($LASTEXITCODE -ne 0) { throw "SMOKE_MIGRATION_FAILED" }
  & $Python -m pados.cli.main doctor
  & ".\scripts\healthcheck.ps1"
  & ".\scripts\backup.ps1"
  $Backup = Get-Content -LiteralPath ".\runtime\logs\last_backup_path.txt" | Select-Object -Last 1
  & ".\scripts\restore.ps1" -BackupPath $Backup
}
finally {
  Pop-Location
}

