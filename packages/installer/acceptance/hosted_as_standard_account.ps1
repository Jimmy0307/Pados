# SPDX-License-Identifier: AGPL-3.0-only
# Only for a disposable hosted computer: the acceptance as a person runs PADOS, under a new account without administrator rights. The account
# of the runner is an elevated administrator, and with these rights PADOS reads no files and starts no MCP servers, on purpose.
# The lines of the run appear here while it works; its exit code is the one of this script. Logs of a failure: standard-account\logs.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true') { throw 'only on a disposable hosted runner: this makes an account on the computer' }
$name = 'padosci'
$out = Join-Path $env:RUNNER_TEMP 'standard-account'
New-Item -ItemType Directory -Path $out | Out-Null

$password = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force  # never shown and never stored
New-LocalUser -Name $name -Password $password -PasswordNeverExpires | Out-Null
Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $name  # Users
$account = [Management.Automation.PSCredential]::new("$env:COMPUTERNAME\$name", $password)
$run = Join-Path $PSScriptRoot 'hosted_run.ps1'
$child = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Credential $account -LoadUserProfile -PassThru `
    -WorkingDirectory $PWD.Path -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$run`"", "`"$out`"")

$script:shown = 0
function Show-NewLines {
    if (-not (Test-Path "$out\said.txt")) { return }
    $lines = @(Get-Content "$out\said.txt" -Encoding utf8 -ErrorAction SilentlyContinue)
    if ($lines.Count -gt $script:shown) { $lines[$script:shown..($lines.Count - 1)]; $script:shown = $lines.Count }
}
$until = (Get-Date).AddMinutes(85)  # the run ends itself after 80 minutes and keeps its logs; the step ends after 90
while (-not $child.HasExited -and (Get-Date) -lt $until) {
    Start-Sleep -Seconds 15
    Show-NewLines
}
Start-Sleep -Seconds 2
Show-NewLines
if (-not (Test-Path "$out\code.txt")) { throw 'the acceptance gave no exit code' }
$answer = "$(Get-Content "$out\code.txt" -Raw)".Trim()
if ($answer -notmatch '^\d+$') { throw "the acceptance gave no exit code: '$answer'" }  # [int]'' would be 0
exit [int]$answer
