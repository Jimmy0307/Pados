# SPDX-License-Identifier: AGPL-3.0-only
# Two questions that the setup program and the uninstaller cannot answer themselves. pados.nsi gives the values in the
# environment and reads the exit code: 0 = nothing found, 10 = found (the output says what), anything else = no answer.
# This file only looks; it changes nothing and ends no process. What it found also goes, as
# UTF-16, into the file that PADOS_SETUP_SAID names: what a program prints is in the code page of the console, which has not every character.
$ErrorActionPreference = 'Stop'

function Full([string]$path) { [IO.Path]::GetFullPath($path).TrimEnd('\') }

# Does a program run from the program folder, or with the data?
function Running {
    $folders = @(@($env:PADOS_SETUP_PROGRAM, $env:PADOS_SETUP_DATA) | Where-Object { $_ } | ForEach-Object { (Full $_) + '\' })
    $server = @()
    if ($env:PADOS_SETUP_DATA) {
        $lock = Join-Path (Full $env:PADOS_SETUP_DATA) 'data\postgres\*\postmaster.pid'
        # A server that starts or stops at this moment leaves the file empty, or takes it away before it is read.
        $server = @(Get-ChildItem -Path $lock -ErrorAction SilentlyContinue | ForEach-Object {
                (Get-Content -LiteralPath $_.FullName -TotalCount 1 -ErrorAction SilentlyContinue) -as [int] } | Where-Object { $_ })
    }
    $names = 'node.exe', 'python.exe', 'pythonw.exe', 'postgres.exe', 'pg_ctl.exe', 'pg_dump.exe', 'pg_restore.exe'
    foreach ($process in Get-CimInstance Win32_Process) {
        if ($process.ProcessId -eq $PID -or $process.Name -eq 'uninstall.exe') { continue }
        # A path that Windows cannot read as one belongs to another program, and is no reason to give no answer at all.
        $program = if ($process.ExecutablePath) { try { Full $process.ExecutablePath } catch { [string]$process.ExecutablePath } } else { '' }
        $line = ([string]$process.CommandLine).Replace('/', '\') + '\'
        $ours = $process.Name -eq 'postgres.exe' -and $server -contains [int]$process.ProcessId
        foreach ($folder in $folders) {
            if ($program.StartsWith($folder, 'OrdinalIgnoreCase')) { $ours = $true }
        }
        # Only our kinds of programs: an editor that has the data folder in its command line is no obstacle.
        if ($folders.Count -gt 1 -and $names -contains $process.Name -and
            $line.IndexOf($folders[1], [StringComparison]::OrdinalIgnoreCase) -ge 0) { $ours = $true }
        if ($ours) { "$($process.Name) ($($process.ProcessId))" }
    }
}

$trusted = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544',
    'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464')  # this account, SYSTEM, Administrators, TrustedInstaller

# What another account may do with a folder to exchange something in it. $rights is a mask of access rights.
function Foreign([string]$folder, [int64]$rights) {
    $item = Get-Item -LiteralPath $folder -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { "$folder is a link" }
    $acl = $item.GetAccessControl('Access, Owner')
    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
    if ($trusted -notcontains $owner) { "$folder belongs to $owner" }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -ne 'Allow' -or $trusted -contains $rule.IdentityReference.Value) { continue }
        if ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) { continue }
        if ([int64]$rule.FileSystemRights -band $rights) { "$folder can be changed by $($rule.IdentityReference.Value)" }
    }
}

# Outside the profile: may another account exchange the program folder, or a folder above it?
function Exposed {
    $folder = Full $env:PADOS_SETUP_PROGRAM
    $root = [IO.Path]::GetPathRoot($folder)
    if ($folder.StartsWith('\\') -or (New-Object IO.DriveInfo $root).DriveType -ne 'Fixed') { "$root is not a disk of this computer"; return }
    # DELETE, DELETE_CHILD, WRITE_DAC, WRITE_OWNER, GENERIC_ALL. The root itself cannot be deleted or renamed.
    $all, $ofRoot = 0x100D0040L, 0x100C0040L
    if (Test-Path -LiteralPath $folder) { Foreign $folder ($all -bor 0x40000116L) }  # and nobody else writes in the program folder
    $above = [IO.Path]::GetDirectoryName($folder)
    if (-not (Test-Path -LiteralPath $above -PathType Container)) { "$above does not exist"; return }
    while ($above) {
        $next = [IO.Path]::GetDirectoryName($above)
        Foreign $above $(if ($next) { $all } else { $ofRoot })
        $above = $next
    }
}

function Say([string[]]$lines) {
    $lines
    if ($env:PADOS_SETUP_SAID) {
        try { [IO.File]::WriteAllText($env:PADOS_SETUP_SAID, ($lines -join "`r`n") + "`r`n", (New-Object Text.UnicodeEncoding $false, $false)) } catch { }
    }
}

try {
    $found = @()
    if ($env:PADOS_SETUP_DO -eq 'exposed') { $found = @(Exposed) }
    else {
        for ($try = 0; $try -lt 15; $try++) {  # a page of the launcher needs a moment to end
            $found = @(Running)
            if (-not $found) { break }
            Start-Sleep -Seconds 1
        }
    }
    if ($found) { Say @($found | Select-Object -First 5); exit 10 }
    exit 0
} catch {
    Say @($_.Exception.Message)
    exit 20
}
