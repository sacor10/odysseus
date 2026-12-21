# launcher.py
"""Dedicated entrypoint for the standalone Windows portable launcher.

Handles:
- Immediate GUI splash screen creation using tkinter.
- Suppressing console stream crashes in windowed GUI mode via NullWriter.
- Spawning system tray icon via pystray and Pillow (lazy-loaded).
- Auto-opening default browser pointing to the running backend.
- Launching the FastAPI server (importing and running app.py).
"""
import os
import atexit
import json
from pathlib import Path
import shutil
import sys
import subprocess
import threading
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
import webbrowser

# PyInstaller multiprocessing children re-enter this executable with a private
# bootstrap argument. Consume it before splash/UI or application imports so a
# spawn-based worker does not relaunch the full desktop application.
if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()

# Define a dummy NullWriter to suppress standard stream crashes (isatty etc.) in GUI mode
class NullWriter:
    def write(self, text):
        pass
    def flush(self):
        pass
    def isatty(self):
        return False

if sys.stdout is None:
    sys.stdout = NullWriter()
if sys.stderr is None:
    sys.stderr = NullWriter()


splash_root = None
_llama_server_process = None
_llama_server_log = None
_llama_server_started_by_us = False
_instance_mutex_handle = None
MODEL_FILENAME = "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
MODEL_PORT = 8000
MODEL_HOST = "127.0.0.1"


class DependencyStartupError(RuntimeError):
    """A required local service could not be made ready."""


def _local_json(url, timeout=1.0):
    opener = build_opener(ProxyHandler({}))
    request = Request(url, headers={"Accept": "application/json"})
    with opener.open(request, timeout=timeout) as response:
        if response.status != 200:
            raise URLError(f"HTTP {response.status}")
        return json.loads(response.read().decode("utf-8"))


def _local_page_ready(url, timeout=1.0):
    opener = build_opener(ProxyHandler({}))
    request = Request(url, headers={"Accept": "text/html"})
    with opener.open(request, timeout=timeout) as response:
        return (
            response.status == 200
            and "text/html" in response.headers.get("Content-Type", "").lower()
        )


def _acquire_single_instance():
    """Prevent a second launcher from reusing a server owned by the first."""
    global _instance_mutex_handle
    if os.name != "nt":
        return True

    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    create_mutex.restype = ctypes.c_void_p
    handle = create_mutex(None, True, "Local\\Odysseus-OneClick")
    if not handle:
        raise DependencyStartupError("Could not create the Odysseus single-instance lock.")
    if ctypes.get_last_error() == 183:
        kernel32.CloseHandle(handle)
        return False
    _instance_mutex_handle = handle
    return True


def _find_local_model():
    configured = os.getenv("ODYSSEUS_LOCAL_MODEL")
    if configured:
        model = Path(os.path.expandvars(configured)).expanduser()
        if model.is_file():
            return model.resolve()
        raise DependencyStartupError(
            f"ODYSSEUS_LOCAL_MODEL points to a file that does not exist:\n{model}"
        )

    cache_root = (
        Path.home()
        / ".cache"
        / "huggingface"
        / "hub"
        / "models--mistralai--Ministral-3-14B-Instruct-2512-GGUF"
        / "snapshots"
    )
    matches = list(cache_root.glob(f"*/{MODEL_FILENAME}"))
    matches = [path for path in matches if path.is_file()]
    if matches:
        return max(matches, key=lambda path: path.stat().st_mtime).resolve()
    raise DependencyStartupError(
        "The Ministral GGUF model was not found.\n\n"
        f"Expected Hugging Face cache file:\n{cache_root}\\<snapshot>\\{MODEL_FILENAME}\n\n"
        "Download the model first, or set ODYSSEUS_LOCAL_MODEL to its full path. "
        "Odysseus was not started."
    )


def _find_llama_server():
    candidates = []
    configured = os.getenv("ODYSSEUS_LLAMA_SERVER")
    if configured:
        executable = Path(os.path.expandvars(configured)).expanduser()
        if executable.is_file():
            return executable.resolve()
        raise DependencyStartupError(
            f"ODYSSEUS_LLAMA_SERVER points to a file that does not exist:\n{executable}"
        )

    bundle_root = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    candidates.extend([
        bundle_root / "llama" / "llama-server.exe",
        bundle_root / "llama-server.exe",
        Path(sys.executable).parent / "llama" / "llama-server.exe",
        Path(sys.executable).parent / "llama-server.exe",
        Path.home() / "llama.cpp" / "build-cuda" / "bin" / "Release" / "llama-server.exe",
        Path.home() / "llama.cpp" / "build" / "bin" / "Release" / "llama-server.exe",
        Path.home() / "bin" / "llama-server.exe",
    ])
    on_path = shutil.which("llama-server")
    if on_path:
        candidates.append(Path(on_path))

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise DependencyStartupError(
        "The native llama.cpp server was not found.\n\n"
        "Install a Windows CUDA build of llama.cpp, or set "
        "ODYSSEUS_LLAMA_SERVER to the full path of llama-server.exe. "
        "Keep the llama.cpp runtime DLLs beside it. Odysseus was not started."
    )


def _model_ids(response):
    if not isinstance(response, dict):
        return []
    models = response.get("data") or response.get("models") or []
    ids = []
    for model in models:
        if isinstance(model, dict):
            ids.extend(
                str(model[key])
                for key in ("id", "name", "model")
                if model.get(key)
            )
    return ids


def _model_matches(expected, response):
    expected_name = expected.name.casefold()
    return any(Path(model_id.replace("\\", "/")).name.casefold() == expected_name
               for model_id in _model_ids(response))


def _local_chat_completion(model_id, timeout=30.0):
    opener = build_opener(ProxyHandler({}))
    payload = json.dumps({
        "model": model_id,
        "messages": [{"role": "user", "content": "Reply with exactly: ready"}],
        "max_tokens": 4,
        "temperature": 0,
        "stream": False,
    }).encode("utf-8")
    request = Request(
        f"http://{MODEL_HOST}:{MODEL_PORT}/v1/chat/completions",
        data=payload,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        method="POST",
    )
    with opener.open(request, timeout=timeout) as response:
        if response.status != 200:
            raise URLError(f"HTTP {response.status}")
        return json.loads(response.read().decode("utf-8"))


def _verify_model_generation(model_ids):
    model_id = next(
        (value for value in model_ids
         if Path(value.replace("\\", "/")).name.casefold() == MODEL_FILENAME.casefold()),
        None,
    )
    if not model_id:
        raise DependencyStartupError(
            "The expected Ministral model was listed as ready, but its model ID "
            "could not be used for a generation check."
        )
    try:
        result = _local_chat_completion(model_id)
    except (OSError, URLError, ValueError) as exc:
        raise DependencyStartupError(
            "Ministral loaded, but its chat-completion readiness check failed:\n"
            f"{exc}\n\nOdysseus was not opened."
        ) from exc
    choices = result.get("choices") if isinstance(result, dict) else None
    message = (
        choices[0].get("message")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict)
        else None
    )
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise DependencyStartupError(
            "Ministral loaded, but its chat-completion readiness check returned "
            "no response text. Odysseus was not opened."
        )


def _endpoint_state(expected_model):
    base = f"http://{MODEL_HOST}:{MODEL_PORT}"
    try:
        health = _local_json(base + "/health")
    except (OSError, URLError, ValueError):
        return "unavailable", []
    if not isinstance(health, dict):
        return "loading", []
    if health.get("status") not in (None, "ok"):
        return "loading", []
    try:
        models = _local_json(base + "/v1/models")
    except (OSError, URLError, ValueError):
        return "loading", []
    ids = _model_ids(models)
    if _model_matches(expected_model, models):
        return "ready", ids
    return "wrong-model", ids


def _server_log_path():
    local_app_data = os.getenv("LOCALAPPDATA")
    root = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return root / "Odysseus" / "logs" / "llama-server.log"


def _startup_timeout():
    try:
        timeout = float(os.getenv("ODYSSEUS_MODEL_START_TIMEOUT", "900"))
    except ValueError as exc:
        raise DependencyStartupError(
            "ODYSSEUS_MODEL_START_TIMEOUT must be a number of seconds."
        ) from exc
    if not 30 <= timeout <= 3600:
        raise DependencyStartupError(
            "ODYSSEUS_MODEL_START_TIMEOUT must be between 30 and 3600 seconds."
        )
    return timeout


def ensure_local_model_server(start_timeout=None):
    """Start Ministral if needed and wait until the expected GGUF is served."""
    global _llama_server_process, _llama_server_log, _llama_server_started_by_us
    model = _find_local_model()
    state, model_ids = _endpoint_state(model)
    if state == "ready":
        _verify_model_generation(model_ids)
        return False
    if state == "wrong-model":
        port = MODEL_PORT
        raise DependencyStartupError(
            f"Port {port} is already serving a different model:\n"
            f"{', '.join(model_ids) or '(model id unavailable)'}\n\n"
            f"Stop that server or configure the correct model on "
            f"{MODEL_HOST}:{port}."
        )

    executable = _find_llama_server()
    port = str(MODEL_PORT)
    base = f"http://{MODEL_HOST}:{port}"
    timeout = _startup_timeout() if start_timeout is None else float(start_timeout)
    log_path = _server_log_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        _llama_server_log = log_path.open("ab", buffering=0)
    except OSError as exc:
        raise DependencyStartupError(
            f"Could not create the llama.cpp log file at {log_path}: {exc}"
        ) from exc

    environment = os.environ.copy()
    environment["CUDA_VISIBLE_DEVICES"] = environment.get("CUDA_VISIBLE_DEVICES", "0")
    environment["PATH"] = str(executable.parent) + os.pathsep + environment.get("PATH", "")
    command = [
        str(executable),
        "--model", str(model),
        "--host", MODEL_HOST,
        "--port", port,
        "-ngl", "99",
        "-c", "20000",
        "--flash-attn", "auto",
    ]
    try:
        _llama_server_process = subprocess.Popen(
            command,
            cwd=str(executable.parent),
            stdin=subprocess.DEVNULL,
            stdout=_llama_server_log,
            stderr=subprocess.STDOUT,
            env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        _llama_server_started_by_us = True
    except OSError as exc:
        _llama_server_log.close()
        _llama_server_log = None
        state, model_ids = _endpoint_state(model)
        if state == "ready":
            _verify_model_generation(model_ids)
            return False
        raise DependencyStartupError(
            f"Could not start llama-server.exe:\n{exc}\n\nLog file: {log_path}"
        ) from exc

    deadline = time.monotonic() + timeout
    while True:
        state, model_ids = _endpoint_state(model)
        if state == "ready":
            try:
                _verify_model_generation(model_ids)
            except DependencyStartupError:
                _stop_local_model_server()
                raise
            return True
        if _llama_server_process.poll() is not None:
            _stop_local_model_server()
            raise DependencyStartupError(
                "llama-server.exe exited before the Ministral model became ready.\n\n"
                f"Review the startup log:\n{log_path}"
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _stop_local_model_server()
            raise DependencyStartupError(
                f"Ministral did not become ready at {base} within {timeout:g} seconds.\n\n"
                f"Review the startup log:\n{log_path}"
            )
        time.sleep(min(1.0, remaining))


def _stop_local_model_server():
    global _llama_server_process, _llama_server_log, _llama_server_started_by_us
    if _llama_server_started_by_us and _llama_server_process is not None:
        if _llama_server_process.poll() is None:
            _llama_server_process.terminate()
            try:
                _llama_server_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _llama_server_process.kill()
                _llama_server_process.wait(timeout=5)
    _llama_server_process = None
    _llama_server_started_by_us = False
    if _llama_server_log is not None:
        _llama_server_log.close()
        _llama_server_log = None


atexit.register(_stop_local_model_server)


def show_startup_error(error):
    message = f"Odysseus did not start because a required dependency is unavailable.\n\n{error}"
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Odysseus startup check", 0x10)
    else:
        print(message, file=sys.stderr)

# If running from a frozen PyInstaller bundle, launch the splash screen IMMEDIATELY
if getattr(sys, 'frozen', False):
    import tkinter as tk

    def show_splash_instantly():
        global splash_root
        try:
            splash_root = tk.Tk()
            splash_root.title("Odysseus")
            splash_root.overrideredirect(True)
            splash_root.configure(bg="#1a1c23")

            # Accented borders
            splash_root.config(highlightbackground="#e06c75", highlightcolor="#e06c75", highlightthickness=1)

            w, h = 360, 160
            ws = splash_root.winfo_screenwidth()
            hs = splash_root.winfo_screenheight()
            x = (ws - w) // 2
            y = (hs - h) // 2
            splash_root.geometry(f"{w}x{h}+{x}+{y}")

            tk.Label(splash_root, text="⛵ Odysseus", font=("Segoe UI", 22, "bold"), bg="#1a1c23", fg="#e06c75").pack(pady=(22, 2))
            tk.Label(splash_root, text="Checking local Ministral and Odysseus...", font=("Segoe UI", 10), bg="#1a1c23", fg="#d1d4e0").pack(pady=2)
            tk.Label(splash_root, text="The app opens only after both services are ready.", font=("Segoe UI", 8, "italic"), bg="#1a1c23", fg="#5c6370").pack(pady=(12, 0))

            splash_root.attributes("-topmost", True)
            splash_root.mainloop()
        except Exception:
            pass

    # Launch the GUI splash screen immediately on a background thread
    threading.Thread(target=show_splash_instantly, daemon=True).start()


def create_tray_image():
    # Generate a beautiful 64x64 icon matching Odysseus brand red accent (#e06c75)
    from PIL import Image, ImageDraw
    image = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
    dc = ImageDraw.Draw(image)
    accent_red = (224, 108, 117, 255)
    light_red = (224, 108, 117, 150)

    # Draw premium sailing boat
    dc.polygon([(32, 10), (32, 45), (12, 45)], fill=accent_red)
    dc.polygon([(32, 18), (32, 45), (48, 45)], fill=light_red)
    dc.polygon([(8, 48), (56, 48), (44, 56), (20, 56)], fill=accent_red)
    return image


def on_open_browser(icon, item, url):
    webbrowser.open(url)


def on_exit(icon, item):
    icon.stop()
    _stop_local_model_server()
    os._exit(0)


def setup_system_tray(url):
    try:
        import pystray
        icon_img = create_tray_image()
        menu = (
            pystray.MenuItem('Open Odysseus', lambda icon, item: on_open_browser(icon, item, url), default=True),
            pystray.MenuItem('Exit', on_exit)
        )
        tray_icon = pystray.Icon(
            "Odysseus",
            icon_img,
            "Odysseus",
            menu
        )
        tray_icon.run()
    except Exception:
        pass


def close_splash():
    try:
        global splash_root
        if splash_root:
            splash_root.after(0, splash_root.destroy)
    except Exception:
        pass


def _wait_for_odysseus(url, server_thread, timeout=90.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not server_thread.is_alive():
            return False
        try:
            if _local_page_ready(url, timeout=1.0):
                return True
        except (OSError, URLError):
            pass
        time.sleep(0.5)
    return False


if __name__ == "__main__":
    try:
        if not _acquire_single_instance():
            close_splash()
            show_startup_error(
                "Odysseus is already running. Use the existing browser window "
                "or exit Odysseus from its notification-area icon before starting it again."
            )
            raise SystemExit(0)
    except DependencyStartupError as exc:
        close_splash()
        show_startup_error(exc)
        raise SystemExit(1)

    try:
        if os.name == "nt" and os.getenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", "1").lower() not in {
            "0", "false", "no", "off",
        }:
            ensure_local_model_server()
    except DependencyStartupError as exc:
        close_splash()
        show_startup_error(exc)
        raise SystemExit(1)

    import uvicorn
    from app import app

    bind_host = os.getenv("APP_BIND", "127.0.0.1")
    bind_port = int(os.getenv("APP_PORT", "7011"))
    url = f"http://{bind_host}:{bind_port}"

    server = uvicorn.Server(uvicorn.Config(
        app,
        host=bind_host,
        port=bind_port,
        log_level="info",
    ))
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()
    if not _wait_for_odysseus(url, server_thread):
        server.should_exit = True
        close_splash()
        show_startup_error(
            f"The Odysseus UI did not become available at {url}/. "
            "Check the application log and make sure the port is available."
        )
        _stop_local_model_server()
        raise SystemExit(1)

    close_splash()
    if getattr(sys, "frozen", False):
        webbrowser.open(url)
        threading.Thread(target=setup_system_tray, args=(url,), daemon=True).start()
    server_thread.join()
