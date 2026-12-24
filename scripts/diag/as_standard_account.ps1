# SPDX-License-Identifier: AGPL-3.0-only
# Only for a disposable hosted computer: runs scripts/diag/accept.ps1 as a new account without administrator rights.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true') { throw 'only on a disposable hosted runner' }
$out = Join-Path $env:RUNNER_TEMP 'standard-account'
New-Item -ItemType Directory -Path $out | Out-Null
$secret = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
New-LocalUser -Name 'padosci' -Password $secret -PasswordNeverExpires | Out-Null
Add-LocalGroupMember -SID 'S-1-5-32-545' -Member 'padosci'
$who = [Management.Automation.PSCredential]::new("$env:COMPUTERNAME\padosci", $secret)
$script = Join-Path $PWD 'scripts\diag\accept.ps1'
$child = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Credential $who -LoadUserProfile -PassThru -WorkingDirectory $PWD.Path `
    -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$script`"", "`"$out`"")
$shown = 0
$until = (Get-Date).AddMinutes(85)
while (-not $child.HasExited -and (Get-Date) -lt $until) {
    Start-Sleep -Seconds 15
    if (Test-Path "$out\said.txt") {
        $lines = @(Get-Content "$out\said.txt" -Encoding utf8 -ErrorAction SilentlyContinue)
        if ($lines.Count -gt $shown) { $lines[$shown..($lines.Count - 1)]; $shown = $lines.Count }
    }
}
Start-Sleep -Seconds 2
if (Test-Path "$out\said.txt") { $lines = @(Get-Content "$out\said.txt" -Encoding utf8); if ($lines.Count -gt $shown) { $lines[$shown..($lines.Count - 1)] } }
if (-not (Test-Path "$out\code.txt")) { throw 'the acceptance gave no exit code' }
exit [int](Get-Content "$out\code.txt")
