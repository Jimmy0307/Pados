# SPDX-License-Identifier: AGPL-3.0-only
# Only for a disposable hosted computer: the acceptance, or the tests with the private PostgreSQL, as a person runs PADOS,
# under a new account without administrator rights. The account of the runner is an elevated administrator, and with these rights PADOS reads
# no files, starts no MCP servers and renews no lost password of the database, on purpose.
# The lines of the run appear here while it works; its exit code is the one of this script. Logs of a failure: standard-account\<what>\logs.
param([ValidateSet('acceptance', 'database')][string]$What = 'acceptance')
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true') { throw 'only on a disposable hosted runner: this makes an account on the computer' }
$name = 'padosci'
$out = Join-Path (Join-Path $env:RUNNER_TEMP 'standard-account') $What
New-Item -ItemType Directory -Path $out | Out-Null

$password = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force  # never shown and never stored
if (Get-LocalUser -Name $name -ErrorAction SilentlyContinue) {
    Set-LocalUser -Name $name -Password $password  # made by an earlier step of this job
} else {
    New-LocalUser -Name $name -Password $password -PasswordNeverExpires | Out-Null
    Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $name  # Users
}
$account = [Management.Automation.PSCredential]::new("$env:COMPUTERNAME\$name", $password)
$run = Join-Path $PSScriptRoot 'hosted_run.ps1'
$child = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Credential $account -LoadUserProfile -PassThru `
    -WorkingDirectory $PWD.Path -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$run`"", "`"$out`"", $What)

$script:shown = 0
function Show-NewLines {
    if (-not (Test-Path "$out\said.txt")) { return }
    $lines = @(Get-Content "$out\said.txt" -Encoding utf8 -ErrorAction SilentlyContinue)
    if ($lines.Count -gt $script:shown) { $lines[$script:shown..($lines.Count - 1)]; $script:shown = $lines.Count }
}
$minutes = @{ acceptance = 85; database = 40 }[$What]  # the acceptance ends itself after 80 and keeps its logs; the steps end after 90 and 45
$until = (Get-Date).AddMinutes($minutes)
while (-not $child.HasExited -and (Get-Date) -lt $until) {
    Start-Sleep -Seconds 15
    Show-NewLines
}
Start-Sleep -Seconds 2
Show-NewLines
if (-not (Test-Path "$out\code.txt")) { throw "the run ($What) gave no exit code" }
$answer = "$(Get-Content "$out\code.txt" -Raw)".Trim()
if ($answer -notmatch '^\d+$') { throw "the run ($What) gave no exit code: '$answer'" }  # [int]'' would be 0
exit [int]$answer
