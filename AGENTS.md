# Rules

## No local-only changes — propagate everything to source control

Do NOT make direct changes to local user settings, registry entries, shortcuts, or installed files unless that exact change is also implemented in source control (application code, installer, or setup scripts). A clean first-time setup on a fresh machine must reproduce the exact working state automatically without hand-patched local state.

## Rebuild and publish `Odysseus-Setup.exe` after changes

After any fix or code change in `C:\source\odysseus` (backend, frontend/setup UI, `launcher.py`, or `desktop-maui/`), always rebuild and re-upload `Odysseus-Setup.exe` to GitHub Release `v1.0.3-desktop` on `sacor10/odysseus` so the one-click download link on `sacor.xyz` stays up to date:

1. Rebuild the standalone Windows setup wizard:
   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\source\odysseus\desktop-maui\build-maui-setup.ps1
   ```
   For wizard-only changes (`desktop-maui/installer/MauiSetup.*`, `SetupCore.cs`), add `-SetupOnly` to reuse the payload already in `dist`.
2. Upload both files to release `v1.0.3-desktop` on `sacor10/odysseus`, **the payload first**. The wizard is a tiny exe that downloads `Odysseus-Payload-<hash>.zip` from the release, so it fails if its payload is missing:
   ```powershell
   gh release upload v1.0.3-desktop (Get-Item "C:\source\odysseus\desktop-maui\dist\Odysseus-Payload-*.zip").FullName --repo sacor10/odysseus
   gh release upload v1.0.3-desktop "C:\source\odysseus\desktop-maui\dist\Odysseus-Setup.exe" --repo sacor10/odysseus --clobber
   ```
   Skip the first command if that payload is already on the release. Keep the previous payload asset so already-downloaded setups still work. Never embed the payload in the exe: Defender scans the whole file before the window can open (20-30 seconds).
   (If the release does not exist yet, create it with `gh release create v1.0.3-desktop ... --latest`.)
3. Verify the direct download URL returns HTTP `200` and matches the built file size:
   ```powershell
   curl.exe -fsIL https://github.com/sacor10/odysseus/releases/latest/download/Odysseus-Setup.exe
   ```

## Testing

Verify changes with deterministic unit tests (`pytest`) rather than sending unsolicited live test prompts to the local LLM or chat endpoints.
