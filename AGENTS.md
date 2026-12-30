# Rules

## No local-only changes — propagate everything to source control

Do NOT make direct changes to local user settings, registry entries, shortcuts, or installed files unless that exact change is also implemented in source control (application code, installer, or setup scripts). A clean first-time setup on a fresh machine must reproduce the exact working state automatically without hand-patched local state.

## Rebuild and publish `Odysseus-Setup.exe` after changes

After any fix or code change in `C:\source\odysseus` (backend, frontend/setup UI, `launcher.py`, or `desktop-maui/`), always rebuild and re-upload `Odysseus-Setup.exe` to GitHub Release `v1.0.3-desktop` on `sacor10/odysseus` so the one-click download link on `sacor.xyz` stays up to date:

1. Rebuild the standalone Windows setup wizard:
   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\source\odysseus\desktop-maui\build-maui-setup.ps1
   ```
2. Re-upload `C:\source\odysseus\desktop-maui\dist\Odysseus-Setup.exe` to release `v1.0.3-desktop` on `sacor10/odysseus`:
   ```powershell
   gh release upload v1.0.3-desktop "C:\source\odysseus\desktop-maui\dist\Odysseus-Setup.exe" --repo sacor10/odysseus --clobber
   ```
   (If the release does not exist yet, create it with `gh release create v1.0.3-desktop ... --latest`.)
3. Verify the direct download URL returns HTTP `200` and matches the built file size:
   ```powershell
   curl.exe -fsIL https://github.com/sacor10/odysseus/releases/latest/download/Odysseus-Setup.exe
   ```

## Testing

Verify changes with deterministic unit tests (`pytest`) rather than sending unsolicited live test prompts to the local LLM or chat endpoints.
