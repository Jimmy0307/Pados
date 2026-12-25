param(
  [string]$OutputDir = "runtime\backups",
  [ValidateSet("native", "wsl", "docker")]
  [string]$RuntimeMode = $(if ($env:PADOS_RUNTIME_MODE) { $env:PADOS_RUNTIME_MODE } else { "native" })
)

$ErrorActionPreference = "Stop"
if ($RuntimeMode -eq "docker") {
  # It wrote one unencrypted dump of one database. restore.ps1 still reads such a dump.
  [Console]::Error.WriteLine(@"
DOCKER_BACKUP_RETIRED: this script saves nothing in docker mode.
Use: pados backup --encrypt --to <new file>
In a checkout: .venv\Scripts\python.exe -m pados.install backup --from-environment --encrypt --to <new file>
It reaches the PostgreSQL in the container by PADOS_DB_HOST and PADOS_DB_PORT (docker-compose.yml: 127.0.0.1 and 55432).
It needs pg_dump on this computer, of a major version not older than that server, and settings that name the operational
and the corpus database. Both databases must exist and be migrated.
"@)
  exit 2
}
$Root = Resolve-Path "$PSScriptRoot\.."
. (Join-Path $PSScriptRoot "lib\Initialize-PadosRuntime.ps1")
$Python = Initialize-PadosRuntime -ProjectRoot $Root
Assert-PadosImportPath -Python $Python -ProjectRoot $Root
$LogDir = Join-Path $Root "runtime\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root $OutputDir) | Out-Null
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$Log = Join-Path $LogDir "backup.log"

Push-Location $Root
try {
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
