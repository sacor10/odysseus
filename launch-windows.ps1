#Requires -Version 5.1
<#
  Odysseus - native Windows launcher (no Docker).

  Create a virtualenv, install dependencies, and start the desktop setup flow.
  Safe to re-run - it skips whatever already exists.

  Usage:
    powershell -ExecutionPolicy Bypass -File .\launch-windows.ps1
    powershell -ExecutionPolicy Bypass -File .\launch-windows.ps1 -Port 7000 -BindHost 127.0.0.1

  Tip: bind 127.0.0.1 (default) for local-only use. Use 0.0.0.0 only when you
  intentionally want other devices on your LAN to reach it.
#>
param(
    [int]$Port = 7000,
    [string]$BindHost = "127.0.0.1"
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Write-Step($msg) { Write-Host ""; Write-Host ("==> " + $msg) -ForegroundColor Cyan }
function Fail($msg) {
    Write-Host ""
    Write-Host ("ERROR: " + $msg) -ForegroundColor Red
    Write-Host ""
    Read-Host "Press Enter to exit"
    exit 1
}

function Install-WithWinget($packageId, $version, $description) {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $winget) {
        Write-Host "Windows Package Manager is unavailable. Install $description manually from its official website."
        return $false
    }
    Write-Host ""
    Write-Host "Optional installation: $description using Windows Package Manager ($packageId, version $version)."
    & $winget.Source show --id $packageId --exact --version $version | Out-Host
    if ($LASTEXITCODE -ne 0) { Write-Host "Package details could not be retrieved."; return $false }
    $approval = Read-Host "Approve the displayed package and its license terms? [y/N]"
    if ($approval -notmatch '^(y|yes)$') { return $false }
    & $winget.Source install --id $packageId --exact --version $version --scope user --accept-package-agreements --accept-source-agreements | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Windows Package Manager failed to install $description." }
    return $true
}

function Test-WindowsBashStub($path) {
    if (-not $path) { return $false }
    $lowered = $path.ToLowerInvariant()
    foreach ($stub in @("system32\bash.exe", "sysnative\bash.exe", "windowsapps\bash.exe")) {
        if ($lowered.Contains($stub)) { return $true }
    }
    return $false
}

function Find-GitBash {
    $cmd = Get-Command bash -ErrorAction SilentlyContinue
    if ($cmd -and -not (Test-WindowsBashStub $cmd.Source)) { return $cmd.Source }

    $roots = @()
    foreach ($name in @("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LocalAppData")) {
        $base = [Environment]::GetEnvironmentVariable($name)
        if ($base) {
            $roots += (Join-Path $base "Git")
            if ($name -eq "LocalAppData") { $roots += (Join-Path $base "Programs\Git") }
        }
    }
    $roots += @("C:\Program Files\Git", "C:\Program Files (x86)\Git")

    foreach ($root in ($roots | Select-Object -Unique)) {
        foreach ($relative in @("bin\bash.exe", "usr\bin\bash.exe")) {
            $candidate = Join-Path $root $relative
            if (Test-Path $candidate) { return $candidate }
        }
    }
    return $null
}

# 1. Check that the Windows dependency lock matches the source requirements.
$lockPath = Join-Path $PSScriptRoot "requirements-windows-lock.txt"
if (-not (Test-Path -LiteralPath $lockPath -PathType Leaf)) {
    Fail "The Windows dependency lock is missing. Restore requirements-windows-lock.txt before continuing."
}
$lockHeader = Get-Content -LiteralPath $lockPath -TotalCount 1
$requirementsText = [IO.File]::ReadAllText((Join-Path $PSScriptRoot "requirements.txt")) -replace "`r`n", "`n"
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $requirementsHash = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($requirementsText))).Replace("-", "")
}
finally {
    $sha.Dispose()
}
if ($lockHeader -ne "# requirements.txt SHA256 (LF): $requirementsHash") {
    Fail "requirements.txt changed without a matching Windows dependency lock. Regenerate and validate the lock before continuing."
}

# 2. Locate a 64-bit Python 3.12 interpreter for the Windows wheel lock.
Write-Step "Checking for Python"
function Get-PythonVersionText($launcher, $launcherArgs) {
    try {
        return (& $launcher @launcherArgs -c "import sys; print('.'.join(map(str, sys.version_info[:3])))" 2>$null).Trim()
    } catch {
        return $null
    }
}

$pyExe = $null
$pyArgs = @()
$pyVersion = $null

$pyLauncher = Get-Command py -ErrorAction SilentlyContinue
if ($pyLauncher) {
    foreach ($v in @("-3.12")) {
        $ver = Get-PythonVersionText $pyLauncher.Source @($v)
        if ($ver) {
            $pyExe = $pyLauncher.Source
            $pyArgs = @($v)
            $pyVersion = $ver
            break
        }
    }
}

if (-not $pyExe) {
    $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pythonCmd) {
        $ver = Get-PythonVersionText $pythonCmd.Source @()
        if ($ver) {
            $versionParts = $ver.Split('.')
            $major = [int]$versionParts[0]
            $minor = [int]$versionParts[1]
            if ($major -eq 3 -and $minor -eq 12) {
                $pyExe = $pythonCmd.Source
                $pyVersion = $ver
            }
        }
    }
}

if ($pyExe -like "*WindowsApps*python.exe") {
    $pyCmd = Get-Command py -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $pyExe = $pyCmd.Source
        $pyArgs = @("-3.12")
    }
}

if (-not $pyExe) {
    if (Install-WithWinget "Python.Python.3.12" "3.12.10" "Python 3.12.10") {
        $candidate = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
        $ver = Get-PythonVersionText $candidate @()
        if ($ver) { $pyExe = $candidate; $pyVersion = $ver }
    }
    if (-not $pyExe) {
        Fail "64-bit Python 3.12 is required for the Windows dependency lock. Install it from https://www.python.org/downloads/ and re-run this script."
    }
}
& $pyExe @pyArgs -c "import struct, sys; sys.exit(0 if sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8 else 1)"
if ($LASTEXITCODE -ne 0) { Fail "The Windows dependency lock requires 64-bit Python 3.12." }
$pythonLabel = ("Using Python {0}: {1} {2}" -f $pyVersion, $pyExe, ($pyArgs -join ' ')).TrimEnd()
Write-Host $pythonLabel

# 3. Create the virtualenv if missing
$venvPy = Join-Path $PSScriptRoot "venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Step "Creating virtual environment (venv)"
    & $pyExe @pyArgs -m venv venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) { Fail "Failed to create the virtual environment." }
} else {
    Write-Host "venv already exists - skipping creation."
}
& $venvPy -c "import struct, sys; sys.exit(0 if sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8 else 1)"
if ($LASTEXITCODE -ne 0) { Fail "The existing venv is not 64-bit Python 3.12. Preserve or move it and create a compatible venv before retrying." }

# 4. Install or update dependencies only after approval.
$dependencyMarker = Join-Path $PSScriptRoot "venv\.odysseus-requirements.sha256"
$dependencyHash = ((Get-FileHash -Algorithm SHA256 -LiteralPath "requirements-bootstrap.txt").Hash +
                   (Get-FileHash -Algorithm SHA256 -LiteralPath $lockPath).Hash)
if (-not (Test-Path -LiteralPath $dependencyMarker) -or
    (Get-Content -LiteralPath $dependencyMarker -Raw).Trim() -ne $dependencyHash) {
    Write-Step "Python dependencies"
    Write-Host "Setup needs approximately 160 MiB of pinned Python wheels from PyPI, plus bootstrap packages."
    Write-Host "These packages have separate licenses; review their PyPI pages and THIRD_PARTY_PROVENANCE.json."
    $approval = Read-Host "Approve the dependency installation? [y/N]"
    if ($approval -notmatch '^(y|yes)$') { Fail "Python dependency installation was not approved." }
    & $venvPy -m pip install --quiet --require-hashes --only-binary=:all: --no-deps -r requirements-bootstrap.txt
    if ($LASTEXITCODE -ne 0) { Fail "TLS dependency bootstrap failed." }
    & $venvPy -m pip install --require-hashes --only-binary=:all: --no-deps -r $lockPath
    if ($LASTEXITCODE -ne 0) { Fail "Dependency install failed. Scroll up for the pip error." }
    & $venvPy -m pip check
    if ($LASTEXITCODE -ne 0) { Fail "The installed dependencies are inconsistent. Resolve the pip check errors before retrying." }
    Set-Content -LiteralPath $dependencyMarker -Value $dependencyHash -Encoding ASCII
}

# 5. The desktop launcher creates its database and opens first-run setup.
# Explicitly authenticated or non-loopback deployments retain normal auth.

# 6. Optional components for integrations and shell tools.
if (-not (Get-Command node.exe -ErrorAction SilentlyContinue)) {
    if (Install-WithWinget "OpenJS.NodeJS.LTS" "22.16.0" "Node.js LTS 22.16.0 (optional integrations)") {
        $nodeDir = Join-Path $env:ProgramFiles "nodejs"
        if (Test-Path (Join-Path $nodeDir "node.exe")) { $env:Path = $nodeDir + ";" + $env:Path }
    } else {
        Write-Host "Node.js was not installed. Some optional integrations will be unavailable."
    }
}

if (-not (Find-GitBash)) {
    Write-Host ""
    Write-Host "NOTE: Git Bash (bash.exe) was not found on PATH." -ForegroundColor Yellow
    Write-Host "      The core app works without it. Native agent Bash remains disabled" -ForegroundColor Yellow
    Write-Host "      by the Windows AppContainer boundary. For other components, install:" -ForegroundColor Yellow
    Write-Host "      https://git-scm.com/download/win" -ForegroundColor Yellow
}

# 7. Point CUDA_PATH at a real CUDA toolkit so GPU llama-cpp-python can import.
$cudaBase = "C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA"
if (Test-Path $cudaBase) {
    $cudaBest = Get-ChildItem $cudaBase -Directory -ErrorAction SilentlyContinue |
        Where-Object { Test-Path (Join-Path $_.FullName "bin") } |
        Sort-Object { try { [version]($_.Name -replace "^v", "") } catch { [version]"0.0" } } -Descending |
        Select-Object -First 1
    if ($cudaBest) {
        $env:CUDA_PATH = $cudaBest.FullName
        Write-Host ("Using CUDA_PATH = " + $cudaBest.FullName) -ForegroundColor Cyan
    }
}

Write-Step "Building trusted Windows containment helper"
$containmentBuild = Join-Path $PSScriptRoot "desktop-maui\containment\build-containment.ps1"
$containmentExe = Join-Path $PSScriptRoot "desktop-maui\containment\OdysseusContainment.exe"
& powershell -NoProfile -ExecutionPolicy Bypass -File $containmentBuild
if ($LASTEXITCODE -ne 0) { Fail "Trusted containment helper build failed." }
if (-not (Test-Path -LiteralPath $containmentExe -PathType Leaf)) {
    Fail "Trusted containment helper was not produced: $containmentExe"
}

# 8. Start the server (use `python -m uvicorn` - bare `uvicorn` may not be on PATH)
# -Port only reaches uvicorn as a flag. Everything that builds a URL for this
# instance - internal_api_base(), companion pairing, the MCP OAuth callback -
# reads APP_PORT, so set it too or they all assume 7000.
$env:APP_PORT = $Port
$env:APP_BIND = $BindHost
$env:ODYSSEUS_SOURCE_DESKTOP = "1"
Write-Step ("Starting Odysseus at http://{0}:{1}" -f $BindHost, $Port)
Write-Host "Press Ctrl+C to stop."
Write-Host ""
& $venvPy launcher.py
