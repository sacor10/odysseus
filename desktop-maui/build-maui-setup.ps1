#Requires -Version 5.1
<#
  Build the Windows setup wizard for the native .NET 10 MAUI (WinUI 3) Odysseus
  desktop app with the bundled headless Python backend (OdysseusBackend.exe).

  Output (upload BOTH to the release, the payload first):
    desktop-maui\dist\Odysseus-Payload-<hash>.zip   the app, fetched by the wizard
    desktop-maui\dist\Odysseus-Setup.exe            the wizard users download

  The payload must stay out of the exe. Windows Defender scans an executable in
  full before it may start, so a self-extracting 286 MB setup showed no window
  for 20-30 seconds after the double-click.

  -SetupOnly rebuilds just the wizard around the payload already in dist.
#>
param(
    [switch]$SetupOnly,
    [string]$ReleaseUrl = ""
)

$ErrorActionPreference = "Stop"

$mauiRoot = $PSScriptRoot
$repoRoot = Split-Path -Parent $mauiRoot
$version = (Get-Content -LiteralPath (Join-Path $repoRoot "VERSION") -Raw).Trim()
if ($version -notmatch '^\d+\.\d+\.\d+$') {
    throw "VERSION must be MAJOR.MINOR.PATCH, got '$version'"
}
if (-not $ReleaseUrl) {
    $ReleaseUrl = "https://github.com/sacor10/odysseus/releases/download/v$version-desktop"
}
$csproj = Join-Path $mauiRoot "OdysseusDesktop\OdysseusDesktop.csproj"
$installerDir = Join-Path $mauiRoot "installer"
$manifest = Join-Path $installerDir "Setup.manifest"
$iconPath = Join-Path $repoRoot "static\icon.ico"
$outDir = Join-Path $mauiRoot "dist"
$outputExe = Join-Path $outDir "Odysseus-Setup.exe"
$maxSetupBytes = 2MB

$framework = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319"
$csc = Join-Path $framework "csc.exe"
if (-not (Test-Path -LiteralPath $csc -PathType Leaf)) {
    throw "The .NET Framework C# compiler was not found: $csc"
}

$work = Join-Path ([IO.Path]::GetTempPath()) ("odysseus-maui-setup-" + [Guid]::NewGuid().ToString("N"))
$staging = Join-Path $work "staging"
New-Item -ItemType Directory -Force -Path $staging | Out-Null
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

function Build-Payload {
    $dotnet = Join-Path $env:LOCALAPPDATA "Microsoft\dotnet\dotnet.exe"
    if (-not (Test-Path -LiteralPath $dotnet -PathType Leaf)) {
        $dotnetCmd = Get-Command dotnet.exe -ErrorAction SilentlyContinue
        if ($dotnetCmd) { $dotnet = $dotnetCmd.Source } else { throw ".NET 10 SDK not found." }
    }

    Write-Host "==> Building bundled headless backend (PyInstaller)..." -ForegroundColor Cyan
    & powershell -ExecutionPolicy Bypass -File (Join-Path $repoRoot "build-windows-portable.ps1") | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "build-windows-portable.ps1 failed." }
    $backendSrc = Join-Path $repoRoot "dist-oneclick-ready\Odysseus.exe"
    $containmentSrc = Join-Path $repoRoot "desktop-maui\containment\OdysseusContainment.exe"
    if (-not (Test-Path -LiteralPath $backendSrc -PathType Leaf)) {
        throw "Bundled backend executable not found: $backendSrc"
    }
    if (-not (Test-Path -LiteralPath $containmentSrc -PathType Leaf)) {
        throw "Trusted containment helper not found: $containmentSrc"
    }

    Write-Host "==> Publishing native .NET 10 MAUI desktop app..." -ForegroundColor Cyan
    & $dotnet publish $csproj -f net10.0-windows10.0.19041.0 -c Release -r win-x64 --self-contained true -o $staging | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed." }

    Write-Host "==> Copying bundled backend into staging and cleaning temporary build output..." -ForegroundColor Cyan
    Copy-Item -LiteralPath $backendSrc -Destination (Join-Path $staging "OdysseusBackend.exe") -Force
    Copy-Item -LiteralPath $containmentSrc -Destination (Join-Path $staging "OdysseusContainment.exe") -Force
    foreach ($tmpBuildDir in @("build-oneclick-ready", "dist-oneclick-ready")) {
        $p = Join-Path $repoRoot $tmpBuildDir
        if (Test-Path -LiteralPath $p) {
            Remove-Item -LiteralPath $p -Recurse -Force
        }
    }

    Write-Host "==> Compiling native uninstaller..." -ForegroundColor Cyan
    & $csc /nologo /target:winexe "/out:$(Join-Path $staging 'Uninstall.exe')" "/win32icon:$iconPath" "/win32manifest:$manifest" `
        /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:Microsoft.CSharp.dll `
        (Join-Path $installerDir "MauiUninstall.cs") | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Compiling MauiUninstall.cs failed." }

    foreach ($required in @(
        "Odysseus.exe",
        "OdysseusBackend.exe",
        "OdysseusContainment.exe",
        "odysseus.ico",
        "Uninstall.exe"
    )) {
        if (-not (Test-Path -LiteralPath (Join-Path $staging $required) -PathType Leaf)) {
            throw "Missing '$required' in the staged app."
        }
    }

    Write-Host "==> Compressing payload archive..." -ForegroundColor Cyan
    $zip = Join-Path $work "payload.zip"
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $staging, $zip, [System.IO.Compression.CompressionLevel]::Optimal, $false)

    # The hash in the name lets already-downloaded setups keep fetching the exact build they expect.
    $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
    Remove-Item -Path (Join-Path $outDir "Odysseus-Payload-*.zip") -Force
    Move-Item -LiteralPath $zip -Destination (Join-Path $outDir "Odysseus-Payload-$($hash.Substring(0, 12)).zip")
}

try {
    if (-not $SetupOnly) { Build-Payload }

    $payloads = @(Get-ChildItem -Path $outDir -Filter "Odysseus-Payload-*.zip")
    if ($payloads.Count -ne 1) {
        throw "Expected exactly one Odysseus-Payload-*.zip in $outDir, found $($payloads.Count)."
    }
    $payload = $payloads[0]
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [System.IO.Compression.ZipFile]::OpenRead($payload.FullName)
    try {
        $helperEntries = @($archive.Entries | Where-Object {
            $_.FullName -ieq "OdysseusContainment.exe"
        })
        if ($helperEntries.Count -ne 1) {
            throw "Payload $($payload.FullName) must contain exactly one root-level OdysseusContainment.exe."
        }
    }
    finally {
        $archive.Dispose()
    }
    $sha256 = (Get-FileHash -LiteralPath $payload.FullName -Algorithm SHA256).Hash.ToLowerInvariant()

    Write-Host "==> Compiling setup wizard..." -ForegroundColor Cyan
    $payloadCs = Join-Path $work "SetupPayload.cs"
    @"
internal static class SetupPayload
{
    public static readonly PayloadInfo Info = new PayloadInfo
    {
        Url = "$ReleaseUrl/$($payload.Name)",
        FileName = "$($payload.Name)",
        Sha256 = "$sha256",
        Size = $($payload.Length)L
    };
}
"@ | Set-Content -LiteralPath $payloadCs -Encoding UTF8

    & $csc /nologo /target:winexe /optimize+ /codepage:65001 "/out:$outputExe" `
        "/win32icon:$iconPath" "/win32manifest:$manifest" "/lib:$framework,$(Join-Path $framework 'WPF')" `
        "/resource:$(Join-Path $installerDir 'MauiSetup.xaml'),MauiSetup.xaml" "/resource:$iconPath,odysseus.ico" `
        /reference:PresentationFramework.dll /reference:PresentationCore.dll /reference:WindowsBase.dll `
        /reference:System.Xaml.dll /reference:System.IO.Compression.dll `
        (Join-Path $installerDir "MauiSetup.cs") (Join-Path $installerDir "SetupCore.cs") $payloadCs
    if ($LASTEXITCODE -ne 0) { throw "Compiling the setup wizard failed." }

    $setupBytes = (Get-Item -LiteralPath $outputExe).Length
    if ($setupBytes -gt $maxSetupBytes) {
        throw "Odysseus-Setup.exe is $setupBytes bytes. Keep it under $maxSetupBytes so antivirus scanning cannot delay its window."
    }

    Write-Host ("Built {0} ({1:n0} KB)" -f $outputExe, ($setupBytes / 1KB)) -ForegroundColor Green
    Write-Host ("Payload {0} ({1:n1} MB)" -f $payload.FullName, ($payload.Length / 1MB)) -ForegroundColor Green
}
finally {
    if (Test-Path -LiteralPath $work) {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}
