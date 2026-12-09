#requires -Version 7.4
# WB_EXPORT_LAUNCHER_WRAPPER_V1
# WB_EXPORT_RUNTIME_PCM_V1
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

$locks = [Collections.Generic.List[IO.FileStream]]::new()
try {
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
        $bundledRelease = [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetFullPath($givenRelease)) -ieq (Join-Path $root 'Release')
        $pcm = !$files.Contains('Release/fmod.dll')
        $pcmCore = '0f62ef79e6c78b8728f7ca82d1a70f25b05fd828860e8b6efe50526c28abc6d2'
        $pcmPins = @{
            'Release/engine.exe' = '25eaa395f323d9973e3ef3257e1e09fc7757a2ce2f351a5d17ae05dda359710a'
            'Release/mimalloc.dll' = '95a6842c1ac301cf72e7dba1cbb597b808343a15792bb0a8921ab5aa66b9d1b2'
            'Release/mimalloc-redirect.dll' = 'f9ffa1bc946e746c3a908ad83887d03d1ba8e16891e19aa119f427005207804e'
        }
        if ($pcm) {
            if (!$bundledRelease) { throw 'Qualified PCM requires the manifest-pinned bundled Release directory.' }
            if ($files[$coreName]['sha256'] -ine $pcmCore) { throw 'Unqualified PCM core launcher.' }
            $coreFile = Assert-PlainFile (Join-Path $root $coreName)
            $locks.Add([IO.File]::Open($coreFile.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read))
            Assert-Hashes $files @($coreName)
            if (@($files.Keys | Where-Object { ($_ -split '/')[-1] -match '^fmod.*[.]dll$' }).Count) {
                throw 'Qualified PCM cannot be mixed with an FMOD DLL.'
            }
            $releaseFiles = @($files.Keys | Where-Object { $_.StartsWith('Release/', [StringComparison]::Ordinal) })
            if ($releaseFiles.Count -ne $pcmPins.Count) { throw 'Unexpected qualified PCM runtime member set.' }
            $releaseDir = Get-Item -LiteralPath (Join-Path $root 'Release') -Force
            if (!$releaseDir.PSIsContainer -or ($releaseDir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'Expected an ordinary qualified PCM Release directory.'
            }
            foreach ($key in $pcmPins.Keys) {
                if (!$files.Contains($key) -or $files[$key]['sha256'] -ine $pcmPins[$key]) {
                    throw "Unqualified PCM runtime manifest member: $key"
                }
                $binary = Assert-PlainFile (Join-Path $root $key)
                # Hold the exact qualified files read-only until the core has copied them.
                $locks.Add([IO.File]::Open($binary.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read))
            }
            Assert-PayloadTree $files 'Release'
            $PSBoundParameters['ReleaseDirectory'] = Join-Path $root 'Release'
        } else {
            if ($files[$coreName]['sha256'] -ieq $pcmCore -or
                ($files.Contains('Release/engine.exe') -and $files['Release/engine.exe']['sha256'] -ieq $pcmPins['Release/engine.exe'])) {
                throw 'Qualified PCM cannot be mixed with an FMOD package.'
            }
            if ($bundledRelease) {
                Assert-Listed $files @('Release/engine.exe', 'Release/fmod.dll', 'Release/mimalloc.dll', 'Release/mimalloc-redirect.dll')
                Assert-PayloadTree $files 'Release'
            }
        }
    } catch {
        throw "WB_EXPORT_RESTORE_INTEGRITY $($_.Exception.Message)"
    }
    & (Join-Path $root $coreName) @PSBoundParameters
} finally {
    foreach ($handle in $locks) { $handle.Dispose() }
}
