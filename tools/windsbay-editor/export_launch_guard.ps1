#requires -Version 7.4
# WB_EXPORT_LAUNCHER_WRAPPER_V1
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ReleaseDirectory,
    [Parameter(Mandatory)][string]$ProjectDirectory,
    [Parameter(Mandatory)][string]$InstanceDirectory,
    [switch]$Diagnostic,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$guardName = 'Start WindsBay Project.ps1'
$coreName = 'Start WindsBay Project Core.ps1'

function Assert-PlainFile([string]$Path) {
    $file = Get-Item -LiteralPath $Path -Force
    if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected an ordinary file: $Path"
    }
    return $file
}

function Assert-PathKey([string]$Key) {
    if (!$Key -or $Key -match '[<>:"\\|?*\x00-\x1f]' -or
        ($Key.Split('/') | Where-Object { !$_ -or $_ -match '[. ]\z' })) {
        throw "Invalid package path: $Key"
    }
}

function Assert-Listed([System.Collections.IDictionary]$Files, [string[]]$Names) {
    foreach ($name in $Names) {
        if (!$Files.Contains($name)) { throw "Missing SHA-256 entry: $name" }
    }
}

function Assert-Hashes([System.Collections.IDictionary]$Files, [string[]]$Names) {
    foreach ($name in $Names) {
        if (!$Files.Contains($name)) { throw "Missing SHA-256 entry: $name" }
        $record = $Files[$name]
        if ($record -isnot [System.Collections.IDictionary] -or $record.Count -ne 2 -or
            $record['sha256'] -isnot [string] -or $record['sha256'] -notmatch '\A[0-9a-f]{64}\z' -or
            ($record['size'] -isnot [int] -and $record['size'] -isnot [long]) -or $record['size'] -lt 0) {
            throw "Invalid SHA-256 entry: $name"
        }
        $file = Assert-PlainFile (Join-Path $root $name)
        if ($file.Length -ne $record['size'] -or
            (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ine $record['sha256']) {
            throw "Restored file does not match export SHA-256: $name"
        }
    }
}

function Assert-PayloadTree([System.Collections.IDictionary]$Files, [string]$Name) {
    $tree = Join-Path $root $Name
    $dir = Get-Item -LiteralPath $tree -Force
    if (!$dir.PSIsContainer -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected an ordinary directory: $Name"
    }
    if (Get-ChildItem -LiteralPath $tree -Force -Recurse -Attributes ReparsePoint | Select-Object -First 1) {
        throw "Restored directory contains a link or junction: $Name"
    }
    $expected = @($Files.Keys | Where-Object { $_.StartsWith("$Name/", [StringComparison]::Ordinal) })
    $actual = @(Get-ChildItem -LiteralPath $tree -Force -Recurse -File | ForEach-Object {
        [IO.Path]::GetRelativePath($root, $_.FullName).Replace('\', '/')
    })
    $actualSet = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($path in $actual) { [void]$actualSet.Add($path) }
    $missing = @($expected | Where-Object { !$actualSet.Contains($_) })
    $extra = @($actual | Where-Object { !$Files.Contains($_) })
    if ($missing.Count -or $extra.Count) {
        $first = if ($missing.Count) { "missing $($missing[0])" } else { "unexpected $($extra[0])" }
        throw "Restored $Name file list differs from export manifest: $first"
    }
    Assert-Hashes $Files $expected
}

try {
    $manifestPath = Join-Path $root 'export-manifest.json'
    $sumPath = Join-Path $root 'SHA256SUMS.txt'
    foreach ($name in @($manifestPath, $sumPath)) {
        if ((Assert-PlainFile $name).Length -gt 16MB) { throw 'Export metadata is too large.' }
    }
    $pins = @(Get-Content -LiteralPath $sumPath -Encoding utf8 | Where-Object {
        $_ -match '\A[0-9a-f]{64}  export-manifest\.json\z'
    })
    if ($pins.Count -ne 1 -or
        (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash -ine $pins[0].Substring(0, 64)) {
        throw 'Restored export manifest does not match SHA256SUMS.txt.'
    }
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding utf8 | ConvertFrom-Json -AsHashtable
    if ($manifest -isnot [System.Collections.IDictionary] -or $manifest.Count -ne 2 -or
        $manifest['schemaVersion'] -ne 1 -or $manifest['files'] -isnot [System.Collections.IDictionary]) {
        throw 'Unsupported export manifest format.'
    }
    $files = $manifest['files']
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($key in $files.Keys) {
        Assert-PathKey $key
        if (!$seen.Add($key)) { throw "Duplicate export path: $key" }
    }
    Assert-Hashes $files @($guardName, $coreName)
    $givenProject = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ProjectDirectory)
    $givenRelease = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ReleaseDirectory)
    # Pin only bundled inputs. An explicitly selected authoring copy is allowed to be edited.
    if ([IO.Path]::TrimEndingDirectorySeparator($givenProject) -ieq (Join-Path $root 'project')) {
        Assert-Listed $files @('project/windsbay.project.json', 'project/engine.ini')
        Assert-PayloadTree $files 'project'
    }
    if ([IO.Path]::TrimEndingDirectorySeparator($givenRelease) -ieq (Join-Path $root 'Release')) {
        Assert-Listed $files @('Release/engine.exe', 'Release/fmod.dll', 'Release/mimalloc.dll', 'Release/mimalloc-redirect.dll')
        Assert-PayloadTree $files 'Release'
    }
} catch {
    throw "WB_EXPORT_RESTORE_INTEGRITY $($_.Exception.Message)"
}
& (Join-Path $root $coreName) @PSBoundParameters
