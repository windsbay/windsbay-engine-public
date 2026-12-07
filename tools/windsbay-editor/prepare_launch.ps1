#requires -Version 7.4
param(
    [Parameter(Mandatory)][string]$Launcher,
    [Parameter(Mandatory)][string]$Release,
    [Parameter(Mandatory)][string]$Project,
    [Parameter(Mandatory)][string]$Instance,
    [switch]$Diagnostic
)

$ErrorActionPreference = 'Stop'
$result = & $Launcher -ReleaseDirectory $Release -ProjectDirectory $Project -InstanceDirectory $Instance -NoLaunch -Diagnostic:$Diagnostic
if ($Diagnostic) {
    $ini = Join-Path $result.SceneDirectory 'engine.ini'
    $config = Get-Content -LiteralPath $ini -Raw
    Set-Content -LiteralPath $ini -Value "diagnostic_script_capture = 1`n$config" -Encoding utf8 -NoNewline
}
$result | Select-Object SceneDirectory, ProfileDirectory, Executable | ConvertTo-Json -Compress
