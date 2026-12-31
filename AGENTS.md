# Rules

## No local-only changes — propagate everything to source control

Do NOT make direct changes to local user settings, registry entries, shortcuts, or installed files unless that exact change is also implemented in source control (application code, installer, or setup scripts). A clean first-time setup on a fresh machine must reproduce the exact working state automatically without hand-patched local state.

## Auto version, then rebuild and publish `Odysseus-Setup.exe`

`VERSION` is the public version. After any fix or code change in `C:\source\odysseus` (backend, frontend/setup UI, `launcher.py`, or `desktop-maui/`), bump the version when the current desktop tag already exists, stamp that version into the app and installer, then rebuild and publish a new GitHub Release so the one-click download link on `sacor.xyz` stays up to date:

1. Auto-bump and stamp the version:
   ```powershell
   C:\source\odysseus\venv\Scripts\python.exe C:\source\odysseus\scripts\auto_version.py --bump-if-released
   ```
   If `v<VERSION>-desktop` is not tagged yet, this keeps the current version and only syncs the stamps.
2. Rebuild the standalone Windows setup wizard:
   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\source\odysseus\desktop-maui\build-maui-setup.ps1
   ```
   The build reads `VERSION` and points the wizard at `https://github.com/sacor10/odysseus/releases/download/v<VERSION>-desktop`.
   For wizard-only changes (`desktop-maui/installer/MauiSetup.*`, `SetupCore.cs`), add `-SetupOnly` to reuse the payload already in `dist`.
3. Create the release if it does not exist, then upload both files, **the payload first**. The wizard is a tiny exe that downloads `Odysseus-Payload-<hash>.zip` from that release, so it fails if its payload is missing:
   ```powershell
   $version = (Get-Content C:\source\odysseus\VERSION -Raw).Trim()
   $tag = "v$version-desktop"
   gh release view $tag --repo sacor10/odysseus 2>$null
   if ($LASTEXITCODE -ne 0) {
     gh release create $tag --repo sacor10/odysseus --latest --title "Odysseus Desktop v$version (Windows)" --notes "Desktop release $version."
   }
   gh release upload $tag (Get-Item "C:\source\odysseus\desktop-maui\dist\Odysseus-Payload-*.zip").FullName --repo sacor10/odysseus
   gh release upload $tag "C:\source\odysseus\desktop-maui\dist\Odysseus-Setup.exe" --repo sacor10/odysseus --clobber
   gh release edit $tag --repo sacor10/odysseus --draft=false --latest
   ```
   Skip the payload upload if that payload is already on the release. Keep previous payload assets so already-downloaded setups still work. Never embed the payload in the exe: Defender scans the whole file before the window can open (20-30 seconds).
4. Verify the direct download URL returns HTTP `200` and matches the built file size:
   ```powershell
   curl.exe -fsIL https://github.com/sacor10/odysseus/releases/latest/download/Odysseus-Setup.exe
   ```

A push to `main` also runs `.github/workflows/auto-version.yml`, which bumps `VERSION` when the current desktop tag is already behind `HEAD`, then creates the matching tag and release.

## Testing

Verify changes with deterministic unit tests (`pytest`) rather than sending unsolicited live test prompts to the local LLM or chat endpoints.
