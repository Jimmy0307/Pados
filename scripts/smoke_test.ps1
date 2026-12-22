param()

$ErrorActionPreference = "Stop"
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

