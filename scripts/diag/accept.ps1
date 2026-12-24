# SPDX-License-Identifier: AGPL-3.0-only
# The acceptance in the session of a standard account. The environment is that of the account, not the one of the runner.
param([string]$Out)
$path = $env:PATH
Get-ChildItem env: | Where-Object { $_.Name -match '^(GITHUB_|RUNNER_|ACTIONS_|PADOS_|PG)' } | ForEach-Object { Remove-Item "env:$($_.Name)" }
$env:USERPROFILE = [Environment]::GetFolderPath('UserProfile')
$env:LOCALAPPDATA = "$env:USERPROFILE\AppData\Local"
$env:APPDATA = "$env:USERPROFILE\AppData\Roaming"
# Windows makes these at the first sign-in at the desktop, which this account never had.
foreach ($folder in "$env:LOCALAPPDATA\Temp", "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup", "$env:USERPROFILE\Desktop", "$env:USERPROFILE\Documents") {
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
}
$env:HOMEDRIVE = 'C:'; $env:HOMEPATH = $env:USERPROFILE.Substring(2); $env:HOME = $env:USERPROFILE
$env:USERNAME = [Environment]::UserName
$env:TEMP = "$env:LOCALAPPDATA\Temp"; $env:TMP = $env:TEMP
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
$env:PATH = $path
$env:PYTHONUTF8 = '1'; $env:PYTHONUNBUFFERED = '1'
$env:GIT_CONFIG_COUNT = '1'; $env:GIT_CONFIG_KEY_0 = 'safe.directory'; $env:GIT_CONFIG_VALUE_0 = '*'
$setup = (Get-Item dist-installer\PADOS-Setup-*-x64.exe).FullName
$zip = (Get-Item dist-installer\PADOS-*-windows-x64.zip).FullName
$python = (Get-Command python.exe).Source
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')
# cmd writes the bytes of Python as they are; PowerShell would change them.
$line = "`"`"$python`" packages\installer\acceptance\run.py --packages dist-npm --work `"$env:LOCALAPPDATA\pados-acceptance`" --limit 80 --evidence dist-installer\acceptance-evidence.json --setup `"$setup`" --zip `"$zip`" >> `"$Out\said.txt`" 2>&1`""
[IO.File]::WriteAllText("$Out\said.txt", "account $env:USERNAME administrator=$admin profile=$env:USERPROFILE`r`n")
& "$env:SystemRoot\System32\cmd.exe" /d /s /c $line
$code = $LASTEXITCODE
if ($code -ne 0) { Copy-Item "$env:LOCALAPPDATA\pados-acceptance\logs of the failure" "$Out\logs" -Recurse -ErrorAction SilentlyContinue }
[IO.File]::WriteAllText("$Out\code.txt", "$code")
