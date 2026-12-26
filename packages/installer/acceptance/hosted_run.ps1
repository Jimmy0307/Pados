# SPDX-License-Identifier: AGPL-3.0-only
# Started by hosted_as_standard_account.ps1 in the session of the new account. The environment becomes that of this account; only PATH stays
# (Python and git of the runner drive the acceptance; what it starts of PADOS gets a PATH with Windows alone).
param([Parameter(Mandatory)][string]$Out, [ValidateSet('acceptance', 'database')][string]$What = 'acceptance')
$ErrorActionPreference = 'Stop'
$code = 1
try {
    Get-ChildItem env: | Where-Object { $_.Name -match '^(GITHUB_|RUNNER_|ACTIONS_|PADOS_|PG)' } | ForEach-Object {
        [Environment]::SetEnvironmentVariable($_.Name, $null)  # Remove-Item does not find a variable that is there without a value
    }
    $env:USERNAME = [Environment]::UserName
    $env:USERPROFILE = [Environment]::GetFolderPath('UserProfile')
    $env:HOMEDRIVE = 'C:'; $env:HOMEPATH = $env:USERPROFILE.Substring(2); $env:HOME = $env:USERPROFILE
    $env:LOCALAPPDATA = "$env:USERPROFILE\AppData\Local"
    $env:APPDATA = "$env:USERPROFILE\AppData\Roaming"
    $env:TEMP = "$env:LOCALAPPDATA\Temp"; $env:TMP = $env:TEMP
    # Windows makes these at the first sign-in at the desktop, which this account never had.
    foreach ($folder in $env:TEMP, "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup", "$env:USERPROFILE\Desktop", "$env:USERPROFILE\Documents") {
        New-Item -ItemType Directory -Force -Path $folder | Out-Null
    }
    $env:PYTHONUTF8 = '1'; $env:PYTHONUNBUFFERED = '1'
    $env:GIT_CONFIG_COUNT = '1'; $env:GIT_CONFIG_KEY_0 = 'safe.directory'; $env:GIT_CONFIG_VALUE_0 = '*'  # the checkout belongs to the runner

    $python = (Get-Command python.exe).Source
    $work = "$env:LOCALAPPDATA\pados-acceptance"
    $role = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    $administrator = $role.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    [IO.File]::WriteAllText("$Out\said.txt", "account $env:USERNAME administrator=$administrator profile=$env:USERPROFILE`r`n")
    if ($administrator) { throw 'this account has administrator rights' }

    if ($What -eq 'database') {
        $does = "-m pytest -q -p no:cacheprovider --tb=short `"--junitxml=$Out\tests.xml`" tests\install\test_local_postgres.py tests\install\test_update_safety.py" +
            " tests\install\test_carried_names.py tests\install\test_moved_home.py"  # what another account owns is refused only here
    } else {
        $setup = (Get-Item dist-installer\PADOS-Setup-*-x64.exe).FullName
        $zip = (Get-Item dist-installer\PADOS-*-windows-x64.zip).FullName
        $does = "packages\installer\acceptance\run.py --hosted --packages dist-npm --work `"$work`" --limit 80" +
            " --evidence dist-installer\acceptance-evidence.json --setup `"$setup`" --zip `"$zip`""
    }
    # cmd writes the bytes of Python as they are; PowerShell would change them.
    & "$env:SystemRoot\System32\cmd.exe" /d /s /c "`"`"$python`" $does >> `"$Out\said.txt`" 2>&1`""
    $code = $LASTEXITCODE
    if ($code -ne 0) { Copy-Item "$work\logs of the failure" "$Out\logs" -Recurse -ErrorAction SilentlyContinue }
} catch {
    [IO.File]::AppendAllText("$Out\said.txt", "$($_.Exception.Message)`r`n")
} finally {
    [IO.File]::WriteAllText("$Out\code.txt", "$code")
}
