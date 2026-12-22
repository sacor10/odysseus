#Requires -Version 5.1
<#
  Build an unsigned per-user setup executable from an already-built portable app.
  The .NET Framework compiler supplied with Windows is used; no packages are installed.
#>
param(
    [string]$PortableExecutable = (Join-Path $PSScriptRoot "dist-oneclick-ready\Odysseus.exe"),
    [string]$OutputPath = (Join-Path $PSScriptRoot "dist-installer\OdysseusSetup.exe")
)

$ErrorActionPreference = "Stop"
$compiler = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw "The .NET Framework C# compiler was not found: $compiler"
}
if (-not (Test-Path -LiteralPath $PortableExecutable -PathType Leaf)) {
    throw "Build the portable executable first: $PortableExecutable"
}
$portable = (Resolve-Path -LiteralPath $PortableExecutable).Path
$output = [IO.Path]::GetFullPath($OutputPath)
$outputDir = [IO.Path]::GetDirectoryName($output)
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null
$work = Join-Path ([IO.Path]::GetTempPath()) ("odysseus-installer-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
try {
    $uninstaller = Join-Path $work "Uninstall.exe"
    $references = @("/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll", "/reference:Microsoft.CSharp.dll")
    & $compiler /nologo /target:winexe "/out:$uninstaller" @references (Join-Path $PSScriptRoot "installer\Uninstall.cs")
    if ($LASTEXITCODE -ne 0) { throw "Compiling the uninstaller failed." }
    & $compiler /nologo /target:winexe "/out:$output" "/win32icon:$PSScriptRoot\static\icon.ico" `
        "/resource:$portable,OdysseusPayload" "/resource:$uninstaller,OdysseusUninstaller" `
        @references (Join-Path $PSScriptRoot "installer\Setup.cs")
    if ($LASTEXITCODE -ne 0) { throw "Compiling the installer failed." }
}
finally {
    Remove-Item -LiteralPath $work -Recurse -Force
}
Write-Host "Unsigned setup executable: $output"
