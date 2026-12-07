#requires -Version 7.4
param(
    [string]$Project,
    [string]$Python
)

$ErrorActionPreference = 'Stop'
$executable = $Python
$prefix = @()
if (!$executable) {
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) {
        $executable = $launcher.Source
        $prefix = @('-3')
    } else {
        $interpreter = Get-Command python -ErrorAction SilentlyContinue
        if ($interpreter) { $executable = $interpreter.Source }
    }
}
if (!$executable) { throw 'Укажи путь к Python 3.11+ с Tk через параметр -Python.' }
$arguments = @('-B', (Join-Path $PSScriptRoot 'editor.py'), 'gui')
if ($Project) { $arguments += $Project }
& $executable @prefix @arguments
if ($LASTEXITCODE -ne 0) { throw "Редактор вернул код $LASTEXITCODE." }
