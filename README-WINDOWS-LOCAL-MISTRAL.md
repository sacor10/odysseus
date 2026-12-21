# Odysseus for Windows: one-click local Ministral

This bundle uses one entry point, `Odysseus.exe`, to start the local Ministral
server and Odysseus in the correct order. Start the model manually only when
you want to run it independently of Odysseus.

The application itself is a PyInstaller **one-file** executable. It extracts
its bundled application files to a temporary directory at startup. The model
weights and CUDA llama.cpp runtime are large external prerequisites and are
not duplicated inside the executable.

## What happens when you launch it

1. Shows a small startup splash while the local services are checked.
2. Finds the configured Ministral GGUF and native `llama-server.exe`.
3. Reuses `http://127.0.0.1:8000` if it is already healthy and serving that
   exact GGUF, then sends a short chat completion to verify it can generate
   text. It does not take over or stop a server it did not start.
4. Otherwise, starts llama.cpp in the background, bound to **127.0.0.1 only**,
   with CUDA GPU offload, a 20,000-token context, and automatic flash
   attention.
5. Waits for the llama.cpp health and model-list APIs to confirm the expected
   model has finished loading, then verifies an actual chat completion before
   proceeding.
6. Starts Odysseus and waits for the UI route to return an HTML page (the
   login page is a valid ready state when authentication is enabled).
7. Only then closes the splash and opens the browser UI.

If a required dependency is missing, the executable shows an error explaining
what is missing and exits without opening the Odysseus UI. The UI will not be
shown with a dead, loading, or wrong-model endpoint.
Only one launcher instance can run at a time. This avoids a second app instance
reusing a model process that would be stopped when the first instance exits.

## Required runtime dependencies

### Application bundle

- Windows 10 22H2 or Windows 11, 64-bit.
- `Odysseus.exe`, produced by `build-windows-portable.ps1`. The companion
  `README-WINDOWS-LOCAL-MISTRAL.md` explains required external runtimes.
- No separately installed Python is needed to run a built bundle.
- The app uses its persistent data under `%USERPROFILE%\.odysseus\data`.

### Ministral model weights

- The file must be named
  `Ministral-3-14B-Instruct-2512-Q4_K_M.gguf`.
- By default, the launcher searches the Hugging Face cache:

  ```text
  %USERPROFILE%\.cache\huggingface\hub\
    models--mistralai--Ministral-3-14B-Instruct-2512-GGUF\
      snapshots\<snapshot>\Ministral-3-14B-Instruct-2512-Q4_K_M.gguf
  ```

- The model is approximately 8.24 GB. Keep enough additional free disk space
  for temporary downloads and application data.
- If you keep the GGUF somewhere else, set `ODYSSEUS_LOCAL_MODEL` to its full
  path before starting `Odysseus.exe`.

### Native llama.cpp server

- A Windows x64 build of llama.cpp that includes `llama-server.exe`.
- Keep all runtime DLLs from the same llama.cpp release beside
  `llama-server.exe`. A CUDA release typically includes `ggml-cuda.dll`, the
  llama/ggml DLLs, and CUDA runtime libraries such as `cudart64_13.dll`,
  `cublas64_13.dll`, and `cublasLt64_13.dll`. Use the complete release folder;
  do not mix DLLs from different builds.
- By default, the launcher checks these locations in order:

  ```text
  <application bundle>\_internal\llama\llama-server.exe
  <application bundle>\_internal\llama-server.exe
  <application bundle>\llama\llama-server.exe
  <application bundle>\llama-server.exe
  %USERPROFILE%\llama.cpp\build-cuda\bin\Release\llama-server.exe
  %USERPROFILE%\llama.cpp\build\bin\Release\llama-server.exe
  %USERPROFILE%\bin\llama-server.exe
  ```

- To use a different installation, set `ODYSSEUS_LLAMA_SERVER` to the full
  path of its `llama-server.exe`. Its DLLs must remain in that executable's
  directory.
- For CUDA acceleration, install a current NVIDIA driver compatible with the
  CUDA runtime shipped with your llama.cpp release. A separate CUDA Toolkit is
  not required when the release's runtime DLLs are present. The launcher asks
  llama.cpp to offload up to 99 layers and selects CUDA device 0 by default.
- For this 14B Q4 model and 20K context, a laptop GPU with 24 GB of VRAM is
  recommended. If another application has reserved too much VRAM, the model
  can fail during load; close GPU-heavy applications and relaunch. CPU-only
  fallback is not the configured performance profile.

## Ports and network scope

- Ministral API: `127.0.0.1:8000` (local machine only).
- Odysseus UI/API: `127.0.0.1:7011` by default.
- Keep the model server bound to loopback. Do not expose port 8000 to a LAN or
  the public internet; it is a local model API, not an authenticated public
  service.
- The local model can run without internet after its files are downloaded.
  Optional web search, calendar synchronization, email, and other integrations
  have their own settings and credentials; the launcher does not claim those
  services are configured merely because the model is online.

## Configuration

Set optional environment variables before launching:

| Variable | Default | Purpose |
| --- | --- | --- |
| `ODYSSEUS_LOCAL_MODEL` | Search the Hugging Face cache for the expected GGUF | Use a GGUF at a different path. |
| `ODYSSEUS_LLAMA_SERVER` | Search the bundle, standard user install folders, then `PATH` | Use a specific `llama-server.exe`. |
| `ODYSSEUS_MODEL_START_TIMEOUT` | `900` seconds | Maximum time to wait for model loading; allowed range is 30–3600 seconds. |
| `ODYSSEUS_REQUIRE_LOCAL_MODEL` | `1` on Windows | Set to `0` only to bypass the local Ministral check and start the general Odysseus app without it. |
| `APP_BIND` | `127.0.0.1` | Odysseus bind address. Keep the loopback default for local-only use. |
| `APP_PORT` | `7011` | Odysseus web/API port. |

Example PowerShell override for a model stored outside the Hugging Face cache:

```powershell
$env:ODYSSEUS_LOCAL_MODEL = 'D:\AI\Models\Ministral-3-14B-Instruct-2512-Q4_K_M.gguf'
$env:ODYSSEUS_LLAMA_SERVER = 'C:\Tools\llama.cpp\llama-server.exe'
& 'C:\Path\To\Odysseus\Odysseus.exe'
```

These are per-process settings. To make them permanent for your Windows user,
use Windows Environment Variables or a shortcut that sets them.

## Normal use and shutdown

- Start the stack by double-clicking `Odysseus.exe`.
- Keep the model loaded while the Odysseus tray icon is running. Use the tray
  menu's **Exit** command to stop Odysseus and a model server that this
  launcher started.
- If an already-running server was reused, **Exit does not stop it**. This
  avoids terminating a service that another application or terminal owns.
- The model server starts without a console window. Its output is written to:

  ```text
  %LOCALAPPDATA%\Odysseus\logs\llama-server.log
  ```

## Troubleshooting

### “The Ministral GGUF model was not found”

Check that the exact Q4_K_M GGUF filename exists in the Hugging Face cache
layout above, or set `ODYSSEUS_LOCAL_MODEL` to the correct full path.

### “The native llama.cpp server was not found”

Install the Windows x64 llama.cpp runtime, including `llama-server.exe`, or set
`ODYSSEUS_LLAMA_SERVER`. Keep the release DLLs next to the executable. If the
server executable starts and immediately exits, inspect its log file for a
missing DLL, incompatible NVIDIA driver, unsupported CUDA runtime, or GPU
memory allocation error.

### “Port 8000 is already serving a different model”

Another server owns the configured model port. Stop that specific service
cleanly, or ensure it is serving the expected GGUF before launching Odysseus.
The launcher will not silently replace a server that is serving another model.

### Model startup times out or exits

Read `%LOCALAPPDATA%\Odysseus\logs\llama-server.log`. Check GPU memory with
`nvidia-smi`, close GPU-heavy programs, and confirm the model file is complete.
For slow storage or first-time CUDA initialization, increase
`ODYSSEUS_MODEL_START_TIMEOUT` (up to 3600 seconds).

### Odysseus does not reach readiness

The browser is intentionally not opened until the Odysseus UI route returns
HTTP 200 with HTML. Check that port 7011 is available and review the Odysseus
application logs under `%USERPROFILE%\.odysseus\data\logs`.

## Build the Windows bundle from source

Build on Windows with Python 3.11 or newer. The build script installs the project's Python requirements and PyInstaller,
then writes the standalone executable and a copy of this guide without
deleting the repository's existing `build` or `dist` directories:

```powershell
powershell -ExecutionPolicy Bypass -File .\build-windows-portable.ps1
```

The executable is:

```text
dist-oneclick-ready\Odysseus.exe
```

The build output is `dist-oneclick-ready\Odysseus.exe`, next to this README.
Model weights and the llama.cpp runtime are deliberately separate prerequisites
so the model and large CUDA libraries are not duplicated in the executable.
