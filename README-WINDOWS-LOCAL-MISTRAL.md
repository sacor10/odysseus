# Odysseus on Windows

The Windows installer and onboarding described here are development builds,
not a validated production release. The installer is unsigned; Windows may
show a warning. A clean-Windows installation, repair and uninstall still need
release verification.

## Install and start

Run `OdysseusSetup.exe`, choose an installation folder and finish the wizard.
The default per-user executable is:

```text
%LOCALAPPDATA%\Programs\Odysseus\Odysseus.exe
```

Pin that executable or its Start menu shortcut to the taskbar. Re-run the
installer in the same folder to repair the application without removing data.
The bundled application does not require Python or Node.js to be installed.
The portable application is a PyInstaller one-file executable.
Optional integrations may have separate dependencies.

## Native agent execution on Windows

The packaged desktop and portable builds include a trusted
`OdysseusContainment.exe` helper. Python agent commands are offered only after
that helper passes a functional Windows AppContainer and Job Object probe for
the active workspace. Git Bash currently cannot create its required MSYS named
directory inside AppContainer, so native Bash remains disabled rather than run
uncontained.

Containment is fail-closed: if the helper or required Win32 facilities are
unavailable, contained execution is withheld. File tools such as read, search,
list, write and patch remain available. Bash is always withheld on Windows
under this boundary. A command that reports `containment unavailable` did not
execute.

Clone-based launches build the same helper from checked-in source. Do not copy
or hand-patch a helper into an installation; use `launch-windows.ps1` or one of
the repository build scripts so the executable, payload and setup remain
reproducible.

On the first launch, local desktop use does not require an Odysseus account.
Odysseus starts without a local model; no model is preselected. Choose one of:

- Inspect a public Hugging Face repository and approve download of a single
  GGUF file, after reviewing its size and model card/license. Downloads use
  public access, not an existing Hugging Face token. The file is pinned to the
  inspected revision and checked against its reported SHA-256. Files without
  an LFS SHA-256, split files, and private or gated repositories are not
  supported by this first-run download flow.
- Select an existing GGUF file.
- Connect an existing model server.
- Connect an HTTPS cloud provider. A short verification prompt is sent to the
  provider and may incur charges.

Desktop setup rejects Qwen, QwQ and QvQ names. Name-based filtering cannot
identify a model whose origin has been hidden or renamed; inspect model cards
before selecting files or external services.

The wizard can install a pinned, integrity-checked Windows llama.cpp `b13584`
runtime after approval: either the **Vulkan GPU** runtime (~30 MB, works across
NVIDIA, AMD, and Intel GPUs with Vulkan drivers; recommended when a GPU is
detected) or the **CPU** runtime (~27 MB, does not use a GPU). Model downloads
are separate and can be much larger. The wizard displays detected RAM, GPU/VRAM,
free disk space, and the managed models directory, along with rough fit
estimates; file size is not a guarantee of available memory, quality or
agent-tool support. Local models start on later Odysseus launches unless the
checkbox is cleared; this does not start Odysseus with Windows.
In desktop mode, old `ODYSSEUS_LOCAL_MODEL` and
`ODYSSEUS_REQUIRE_LOCAL_MODEL` environment variables do not override the
wizard's saved choice or auto-start setting.

Odysseus checks that the chosen model can produce a short response. This
confirms connectivity, not the accuracy of its answers or its ability to use
agent tools. Small or incompatible models may not work well for chat or agent
tasks. Existing externally managed servers are never stopped by the launcher.
Desktop mode does not automatically select an embedding model. Semantic memory
and retrieval may be unavailable until you explicitly configure an embedding
endpoint and model, or set `FASTEMBED_MODEL` to a supported model you choose.
The latter can download that separate embedding model on first use; review its
source, size and license first. Configured remote endpoints receive text to embed.
Optional local transcription and image-mask features likewise require an
explicit `ODYSSEUS_STT_MODEL`, `ODYSSEUS_SAM_MODEL`, or
`ODYSSEUS_GROUNDING_MODEL` choice in desktop mode; their first use may download
the chosen model. Review its source, size and license before configuring it.
Local Kokoro speech synthesis requires `ODYSSEUS_TTS_MODEL=hexgrad/Kokoro-82M`
and may download that model on first use.
Remote speech providers also require the corresponding environment variable
to match the selected model; they receive the audio or text you submit.
In first-run testing, one local model invented news and a workspace tool result,
and could not report the executable location. Do not rely on these capabilities
until the live-model release tests pass for the model you choose.

## Uninstall

Use Windows Installed apps to uninstall. The uninstaller asks separately whether
to delete personal data and logs, and whether to delete downloaded models and
the managed runtime. It confirms the selected folders before deletion:
`%USERPROFILE%\.odysseus\data`, `models`, `runtime`, and
`%LOCALAPPDATA%\Odysseus\logs`. Files outside those folders, including imported GGUF files, are not deleted.
Linked data folders are not recursively removed. Close Odysseus first.

## Clone-based setup

On Windows, run:

```powershell
git clone https://github.com/sacor10/odysseus.git
cd odysseus
powershell -ExecutionPolicy Bypass -File .\launch-windows.ps1
```

The script builds the checked-in Windows containment helper, asks before
installing Python packages, and can offer Python and
optional Node.js through Windows Package Manager. If Windows Package Manager
is missing or cannot supply the specified version, install the component
manually from its official source. Clone-based setup keeps its data in the
repository's `data` directory unless `ODYSSEUS_DATA_DIR` is set; it does not
automatically migrate a packaged installation's profile.
The Windows bootstrap requires 64-bit Python 3.12 and installs the pinned,
hash-verified wheels in `requirements-windows-lock.txt` (approximately 160 MiB,
plus bootstrap packages). An existing `venv`
using another Python version must be preserved or moved aside before retrying.
When `requirements.txt` changes, regenerate and validate the Windows lock
before using this bootstrap. Clean-Windows validation is still required.

Existing authentication settings and non-loopback deployments remain
authenticated. Keep network-accessible deployments authenticated and do not
expose the local model server publicly. In account-free desktop mode the app
restricts requests to its loopback origin, but other software running as the
same Windows user is not a security boundary.

## Build and validate

On Windows with Python 3.11+ and the project build dependencies:

```powershell
powershell -ExecutionPolicy Bypass -File .\build-windows-portable.ps1
powershell -ExecutionPolicy Bypass -File .\build-windows-installer.ps1
```

The unsigned outputs are `dist-oneclick-ready\Odysseus.exe` and
`dist-installer\OdysseusSetup.exe`. The portable build script installs the
project's Python build dependencies. Release artifacts require appropriate code
signing and independent clean-machine testing.

To run the packaged first-run prompt test, install the repository's existing
Playwright dependencies, exit other Odysseus instances, and supply a model
you chose explicitly:

```powershell
node .\scripts\test-windows-first-run.mjs --exe .\dist-oneclick-ready\Odysseus.exe --model C:\Models\chosen-model.gguf
```

Pass `--runtime vulkan` to test with the pinned Vulkan GPU runtime instead of
the default CPU runtime (`--runtime cpu`).

The test uses temporary application data, approves and downloads the selected
managed runtime, selects the supplied model, sends real prompts through the UI, and
restarts with model auto-start both disabled and enabled. It requires internet
access for the runtime and news checks. Add `--basic-only` to skip the news,
executable-location and agent-tool prompts; the runtime download still
requires internet. A failed prompt is a failure, not proof the installation
works. This isolated-profile test is not a clean-Windows VM test. Windows CI
checks deterministic setup contracts and installer compilation only; it does
not replace live-model, live GPU-model, installer-lifecycle, or clean-VM testing.

With the project's existing Python and Node test dependencies installed, run
the onboarding UI regression tests with:

```powershell
node --test .\tests\desktopSetupUi.test.mjs .\tests\firstRunSse.test.mjs
```

The UI test uses Microsoft Edge when installed at its standard Windows path,
or the browser specified by `ODYSSEUS_TEST_BROWSER`.

## Troubleshooting

- The model server uses `127.0.0.1:8000`; Odysseus defaults to
  `127.0.0.1:7011` in the packaged app. A conflicting model server is not
  stopped or silently replaced.
- Inspect `%LOCALAPPDATA%\Odysseus\logs\llama-server.log` if a local model
  fails to load. Models and contexts can require much more RAM than their file
  size.
- To use an existing compatible runtime, set `ODYSSEUS_LLAMA_SERVER` to its
  `llama-server.exe` path before launching. Keep its matching DLLs alongside it.
- The packaged app stores data under `%USERPROFILE%\.odysseus\data`. Its
  browser-based UI is local; closing the browser does not stop the app. Use
  the notification-area icon's **Exit** command to stop its owned model server.
- Desktop NPX-based integrations are disabled by default to avoid unapproved
  package downloads. `ODYSSEUS_ENABLE_DESKTOP_NPX_MCP=1` explicitly enables
  their existing startup behavior, which can download packages.
