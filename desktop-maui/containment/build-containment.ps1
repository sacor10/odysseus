#Requires -Version 5.1
param(
    [string]$OutputPath = "",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$sourceRoot = $PSScriptRoot
$framework = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319"
$csc = Join-Path $framework "csc.exe"
if (-not (Test-Path -LiteralPath $csc -PathType Leaf)) {
    throw "The .NET Framework C# compiler was not found: $csc"
}

if (-not $OutputPath) {
    $OutputPath = Join-Path $sourceRoot "OdysseusContainment.exe"
}
$resolvedOutput = [IO.Path]::GetFullPath($OutputPath)
$outputDir = Split-Path -Parent $resolvedOutput
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null

$sources = @(
    (Join-Path $sourceRoot "Program.cs"),
    (Join-Path $sourceRoot "ContainmentSession.cs"),
    (Join-Path $sourceRoot "NativeMethods.cs"),
    (Join-Path $sourceRoot "Properties\AssemblyInfo.cs")
)
$manifest = Join-Path $sourceRoot "OdysseusContainment.manifest"

$lastSourceWrite = ($sources + $manifest + (Join-Path $sourceRoot "build-containment.ps1")) |
    Get-Item |
    Sort-Object LastWriteTimeUtc -Descending |
    Select-Object -First 1 -ExpandProperty LastWriteTimeUtc
if (-not $Force -and
    (Test-Path -LiteralPath $resolvedOutput -PathType Leaf) -and
    (Get-Item -LiteralPath $resolvedOutput).LastWriteTimeUtc -ge $lastSourceWrite) {
    Write-Host ("Using existing trusted containment helper: {0}" -f $resolvedOutput)
    return
}

& $csc /nologo /target:exe /platform:x64 /optimize+ /debug- /langversion:5 `
    /win32manifest:$manifest /out:$resolvedOutput `
    /reference:System.dll /reference:System.Core.dll /reference:System.Web.Extensions.dll `
    @sources
if ($LASTEXITCODE -ne 0) {
    throw "Compiling OdysseusContainment.exe failed."
}

if (-not (Test-Path -LiteralPath $resolvedOutput -PathType Leaf) -or
    (Get-Item -LiteralPath $resolvedOutput).Length -eq 0) {
    throw "OdysseusContainment.exe was not produced."
}

Write-Host ("Built trusted containment helper: {0}" -f $resolvedOutput) -ForegroundColor Green
