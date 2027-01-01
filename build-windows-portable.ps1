#Requires -Version 5.1
<#
  Build a portable Windows distribution for Odysseus.

  Output layout:
    dist-oneclick-ready\Odysseus.exe
    dist-oneclick-ready\README-WINDOWS-LOCAL-MISTRAL.md

  The app then keeps using its normal filesystem layout when frozen.

  Usage:
    powershell -ExecutionPolicy Bypass -File .\build-windows-portable.ps1
#>

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Write-Step($msg) { Write-Host ""; Write-Host ("==> " + $msg) -ForegroundColor Cyan }
function Fail($msg) {
    Write-Host ""
    Write-Host ("ERROR: " + $msg) -ForegroundColor Red
    exit 1
}

Write-Step "Checking for Python"
$pyExe = $null
foreach ($candidate in @(".\.venv\Scripts\python.exe", ".\venv\Scripts\python.exe")) {
    if (Test-Path $candidate) {
        $pyExe = (Resolve-Path $candidate).Path
        break
    }
}
if (-not $pyExe) {
    foreach ($c in @("py", "python")) {
        $cmd = Get-Command $c -ErrorAction SilentlyContinue
        if ($cmd) { $pyExe = $cmd.Source; break }
    }
    if ($pyExe -like "*WindowsApps*python.exe") {
        $pyCmd = Get-Command py -ErrorAction SilentlyContinue
        if ($pyCmd) {
            $pyExe = $pyCmd.Source
        }
    }
}
if (-not $pyExe) {
    Fail "Python not found on PATH. Install Python 3.11+ first."
}
Write-Host ("Using Python: " + $pyExe)

Write-Step "Building trusted Windows containment helper"
$containmentBuild = Join-Path $PSScriptRoot "desktop-maui\containment\build-containment.ps1"
$containmentExe = Join-Path $PSScriptRoot "desktop-maui\containment\OdysseusContainment.exe"
& powershell -NoProfile -ExecutionPolicy Bypass -File $containmentBuild
if ($LASTEXITCODE -ne 0) { Fail "Trusted containment helper build failed." }
if (-not (Test-Path -LiteralPath $containmentExe -PathType Leaf)) {
    Fail "Trusted containment helper was not produced: $containmentExe"
}

Write-Step "Installing build dependencies"
& $pyExe -m pip install --quiet --require-hashes --only-binary=:all: --no-deps -r requirements-bootstrap.txt
if ($LASTEXITCODE -ne 0) { Fail "TLS build dependency bootstrap failed." }
& $pyExe -m pip install -r requirements.txt pyinstaller pystray Pillow
if ($LASTEXITCODE -ne 0) { Fail "Dependency install failed." }

Write-Step "Building portable exe bundle"
$distPath = Join-Path $PSScriptRoot "dist-oneclick-ready"
$workPath = Join-Path $PSScriptRoot "build-oneclick-ready"
Write-Host ("Output directory: " + $distPath)

$dataArgs = @(
    "--add-data", "$PSScriptRoot\licenses;licenses",
    "--add-data", "$PSScriptRoot\THIRD_PARTY_PROVENANCE.json;.",
    "--add-data", "$PSScriptRoot\ACKNOWLEDGMENTS.md;.",
    "--add-data", "$PSScriptRoot\LICENSE;.",
    "--add-data", "$PSScriptRoot\static;static",
    "--add-data", "$PSScriptRoot\scripts;scripts",
    "--add-data", "$PSScriptRoot\mcp_servers;mcp_servers",
    "--add-data", "$PSScriptRoot\services\hwfit\data;services/hwfit/data",
    "--add-data", "$PSScriptRoot\config;config",
    "--add-data", "$PSScriptRoot\.env.example;.env.example",
    "--add-data", "$PSScriptRoot\VERSION;.",
    "--add-binary", "$containmentExe;."
)

$analysisDir = Join-Path ([System.IO.Path]::GetTempPath()) ("odysseus-build-" + [guid]::NewGuid().ToString("N"))
$savedDataDir = [Environment]::GetEnvironmentVariable("ODYSSEUS_DATA_DIR", "Process")
$savedDatabaseUrl = [Environment]::GetEnvironmentVariable("DATABASE_URL", "Process")
$savedPyInstallerDir = [Environment]::GetEnvironmentVariable("PYINSTALLER_CONFIG_DIR", "Process")
New-Item -ItemType Directory -Path $analysisDir | Out-Null
try {
    $env:ODYSSEUS_DATA_DIR = Join-Path $analysisDir "data"
    [Environment]::SetEnvironmentVariable("DATABASE_URL", $null, "Process")
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $analysisDir "pyinstaller"
    & $pyExe -m PyInstaller --noconfirm --clean --onefile --distpath $distPath --workpath $workPath --specpath $workPath --noconsole --icon="$PSScriptRoot\static\icon.ico" --name Odysseus --collect-all caldav --collect-all ddgs --collect-all huggingface_hub --collect-submodules mcp.server --hidden-import pystray --collect-all pystray @dataArgs launcher.py
    $buildExitCode = $LASTEXITCODE
}
finally {
    [Environment]::SetEnvironmentVariable("ODYSSEUS_DATA_DIR", $savedDataDir, "Process")
    [Environment]::SetEnvironmentVariable("DATABASE_URL", $savedDatabaseUrl, "Process")
    [Environment]::SetEnvironmentVariable("PYINSTALLER_CONFIG_DIR", $savedPyInstallerDir, "Process")
    Remove-Item -LiteralPath $analysisDir -Recurse -Force -ErrorAction Stop
}
if ($buildExitCode -ne 0) { Fail "PyInstaller build failed." }
Copy-Item -LiteralPath "README-WINDOWS-LOCAL-MISTRAL.md" -Destination (Join-Path $distPath "README-WINDOWS-LOCAL-MISTRAL.md") -Force

Write-Host ""
Write-Host "Build complete." -ForegroundColor Green
Write-Host "Single-file application: $distPath\Odysseus.exe" -ForegroundColor Green
Write-Host "Dependency guide: $distPath\README-WINDOWS-LOCAL-MISTRAL.md" -ForegroundColor Green
Write-Host "The first-run wizard can install a runtime and helps you choose a model." -ForegroundColor Green