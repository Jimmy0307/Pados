param(
  [string]$OutputDir = "runtime\backups",
  [ValidateSet("native", "wsl", "docker")]
  [string]$RuntimeMode = $(if ($env:PADOS_RUNTIME_MODE) { $env:PADOS_RUNTIME_MODE } else { "native" })
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path "$PSScriptRoot\.."
. (Join-Path $PSScriptRoot "lib\Initialize-PadosRuntime.ps1")
$Python = Initialize-PadosRuntime -ProjectRoot $Root
Assert-PadosImportPath -Python $Python -ProjectRoot $Root
$LogDir = Join-Path $Root "runtime\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root $OutputDir) | Out-Null
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$Backup = Join-Path $Root "$OutputDir\pados_$Timestamp.dump"
$Log = Join-Path $LogDir "backup.log"

Push-Location $Root
try {
  if ($RuntimeMode -eq "docker") {
    cmd /c "docker --context default compose exec -T postgres pg_dump -U pados -d pados -Fc -f /tmp/pados.dump > ""$Log"" 2>&1"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    cmd /c "docker --context default cp pados-postgres:/tmp/pados.dump ""$Backup"" >> ""$Log"" 2>&1"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Output $Backup | Tee-Object -FilePath (Join-Path $LogDir "last_backup_path.txt")
    exit 0
  }

  if ($RuntimeMode -eq "wsl") {
    "PADOS_RUNTIME_MODE=wsl selected. Run pg_dump inside WSL using the same database settings." | Out-File -FilePath $Log -Encoding utf8
    exit 2
  }

  # A backup set: every configured PADOS database, the stored files and a SHA-256 manifest.
  Get-Command "pg_dump" -ErrorAction Stop | Out-Null
  $Set = Join-Path $Root "$OutputDir\pados_$Timestamp"
  & $Python -m pados.install backup --from-environment --to $Set > $Log
  if ($LASTEXITCODE -ne 0) { Get-Content $Log; exit $LASTEXITCODE }
  Write-Output $Set | Tee-Object -FilePath (Join-Path $LogDir "last_backup_path.txt")
  exit 0
}
finally {
  Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
  Pop-Location
}
