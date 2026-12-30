#Requires -Version 5.1
<#
  Build a standalone one-click Windows setup wizard (Odysseus-Setup.exe) for
  the native .NET 10 MAUI (WinUI 3) Odysseus desktop app with the bundled
  headless Python backend (OdysseusBackend.exe).

  Output:
    desktop-maui\dist\Odysseus-Setup.exe
#>

$ErrorActionPreference = "Stop"

$mauiRoot = $PSScriptRoot
$repoRoot = Split-Path -Parent $mauiRoot
$csproj = Join-Path $mauiRoot "OdysseusDesktop\OdysseusDesktop.csproj"
$setupCs = Join-Path $mauiRoot "installer\MauiSetup.cs"
$uninstallCs = Join-Path $mauiRoot "installer\MauiUninstall.cs"
$iconPath = Join-Path $repoRoot "static\icon.ico"
$outDir = Join-Path $mauiRoot "dist"
$outputExe = Join-Path $outDir "Odysseus-Setup.exe"

$dotnet = Join-Path $env:LOCALAPPDATA "Microsoft\dotnet\dotnet.exe"
if (-not (Test-Path -LiteralPath $dotnet -PathType Leaf)) {
    $dotnetCmd = Get-Command dotnet.exe -ErrorAction SilentlyContinue
    if ($dotnetCmd) { $dotnet = $dotnetCmd.Source } else { throw ".NET 10 SDK not found." }
}

$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $csc -PathType Leaf)) {
    throw "The .NET Framework C# compiler was not found: $csc"
}

$work = Join-Path ([IO.Path]::GetTempPath()) ("odysseus-maui-setup-" + [Guid]::NewGuid().ToString("N"))
$staging = Join-Path $work "staging"
$payloadZip = Join-Path $work "OdysseusPayload.zip"
$stubExe = Join-Path $work "MauiSetupStub.exe"
New-Item -ItemType Directory -Force -Path $staging | Out-Null
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

try {
    Write-Host "==> 1. Building bundled headless backend (PyInstaller)..." -ForegroundColor Cyan
    & powershell -ExecutionPolicy Bypass -File (Join-Path $repoRoot "build-windows-portable.ps1")
    if ($LASTEXITCODE -ne 0) { throw "build-windows-portable.ps1 failed." }
    $backendSrc = Join-Path $repoRoot "dist-oneclick-ready\Odysseus.exe"
    if (-not (Test-Path -LiteralPath $backendSrc -PathType Leaf)) {
        throw "Bundled backend executable not found: $backendSrc"
    }

    Write-Host "==> 2. Publishing native .NET 10 MAUI desktop app..." -ForegroundColor Cyan
    & $dotnet publish $csproj -f net10.0-windows10.0.19041.0 -c Release -r win-x64 --self-contained true -o $staging
    if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed." }

    Write-Host "==> 3. Copying bundled backend into staging and cleaning temporary build output..." -ForegroundColor Cyan
    Copy-Item -LiteralPath $backendSrc -Destination (Join-Path $staging "OdysseusBackend.exe") -Force
    foreach ($tmpBuildDir in @("build-oneclick-ready", "dist-oneclick-ready")) {
        $p = Join-Path $repoRoot $tmpBuildDir
        if (Test-Path -LiteralPath $p) {
            Remove-Item -LiteralPath $p -Recurse -Force
        }
    }

    Write-Host "==> 4. Compiling native uninstaller..." -ForegroundColor Cyan
    & $csc /nologo /target:winexe "/out:$(Join-Path $staging 'Uninstall.exe')" "/win32icon:$iconPath" `
        /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:Microsoft.CSharp.dll `
        $uninstallCs
    if ($LASTEXITCODE -ne 0) { throw "Compiling MauiUninstall.cs failed." }

    Write-Host "==> 5. Compressing payload archive..." -ForegroundColor Cyan
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $staging,
        $payloadZip,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $false
    )

    Write-Host "==> 6. Compiling setup wizard stub..." -ForegroundColor Cyan
    & $csc /nologo /target:winexe "/out:$stubExe" "/win32icon:$iconPath" `
        /reference:System.Windows.Forms.dll /reference:System.Drawing.dll `
        /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll `
        /reference:Microsoft.CSharp.dll `
        $setupCs
    if ($LASTEXITCODE -ne 0) { throw "Compiling MauiSetup.cs failed." }

    Write-Host "==> 7. Assembling self-extracting Odysseus-Setup.exe (with SFX ZIP offsets)..." -ForegroundColor Cyan
    if (Test-Path -LiteralPath $outputExe) {
        Remove-Item -LiteralPath $outputExe -Force
    }
    $outStream = [IO.File]::Create($outputExe)
    try {
        $stubStream = [IO.File]::OpenRead($stubExe)
        try { $stubStream.CopyTo($outStream) } finally { $stubStream.Dispose() }
        $zipStream = [IO.File]::OpenRead($payloadZip)
        try { $zipStream.CopyTo($outStream) } finally { $zipStream.Dispose() }
    }
    finally {
        $outStream.Dispose()
    }

    # Adjust Central Directory local header offsets and EOCD CD offset by stub length
    # so .NET Framework ZipFile.OpenRead / ZipArchive reads the archive natively.
    $pyAdjust = Join-Path $repoRoot "venv\Scripts\python.exe"
    $adjustScript = @'
import struct
import sys

path = sys.argv[1]
with open(path, "rb") as f:
    data = bytearray(f.read())
eocd = data.rfind(b"PK\x05\x06")
if eocd < 0:
    raise RuntimeError("ZIP EOCD signature not found")
entries, cd_size, cd_off = struct.unpack_from("<HII", data, eocd + 10)
stub = eocd - cd_size - cd_off
if stub <= 0 or data[stub:stub + 4] != b"PK\x03\x04":
    raise RuntimeError(f"Unexpected SFX stub offset: {stub}")
pos = stub + cd_off
for i in range(entries):
    if data[pos:pos + 4] != b"PK\x01\x02":
        raise RuntimeError(f"Invalid CD entry signature at {pos} (index {i})")
    fl, el, cl = struct.unpack_from("<HHH", data, pos + 28)
    (lh,) = struct.unpack_from("<I", data, pos + 42)
    struct.pack_into("<I", data, pos + 42, lh + stub)
    pos += 46 + fl + el + cl
if pos != eocd:
    raise RuntimeError(f"CD end mismatch: {pos} != {eocd}")
struct.pack_into("<I", data, eocd + 16, cd_off + stub)
with open(path, "wb") as f:
    f.write(data)
print(f"Patched {entries} CD entries + EOCD (stub_len={stub})")
'@
    $adjustScript | & $pyAdjust - $outputExe
    if ($LASTEXITCODE -ne 0) { throw "Adjusting SFX ZIP offsets failed." }

    Write-Host "==> 8. Verifying self-extracting archive..." -ForegroundColor Cyan
    $archive = [System.IO.Compression.ZipFile]::OpenRead($outputExe)
    try {
        $names = @($archive.Entries | ForEach-Object { $_.FullName -replace '\\', '/' })
        foreach ($required in @("Odysseus.exe", "OdysseusBackend.exe", "odysseus.ico", "Uninstall.exe")) {
            if ($names -notcontains $required) {
                throw "Verification failed: missing '$required' inside $outputExe"
            }
        }
        Write-Host ("Verified {0} entries inside {1}" -f $names.Count, $outputExe) -ForegroundColor Green
    }
    finally {
        $archive.Dispose()
    }

    $sizeMb = [math]::Round((Get-Item -LiteralPath $outputExe).Length / 1MB, 1)
    Write-Host ("Built standalone setup wizard: {0} ({1} MB)" -f $outputExe, $sizeMb) -ForegroundColor Green
}
finally {
    if (Test-Path -LiteralPath $work) {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}
