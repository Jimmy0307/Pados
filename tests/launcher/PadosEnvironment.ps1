# The launchers let the process environment win over .env, as pados does. A test must therefore not inherit the PADOS_*
# variables of the shell that starts Pester. Dot-source this file, then call Clear- first and Restore- in a finally.
function Clear-PadosEnvironment {
    $saved = @{}
    foreach ($item in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'PADOS_*' })) {
        $saved[$item.Name] = $item.Value
        [Environment]::SetEnvironmentVariable($item.Name, $null, 'Process')
    }
    return $saved
}

function Restore-PadosEnvironment([hashtable]$Saved) {
    foreach ($item in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'PADOS_*' })) {
        [Environment]::SetEnvironmentVariable($item.Name, $null, 'Process')
    }
    foreach ($name in $Saved.Keys) { [Environment]::SetEnvironmentVariable($name, $Saved[$name], 'Process') }
}
