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


def _run_frozen_mcp():
    if not getattr(sys, "frozen", False) or len(sys.argv) != 3 or sys.argv[1] != "--builtin-mcp":
        return False
    scripts = {
        "image_gen": "image_gen_server.py",
        "memory": "memory_server.py",
        "rag": "rag_server.py",
        "email": "email_server.py",
    }
    server = sys.argv[2]
    if server not in scripts:
        raise SystemExit("Unknown built-in MCP server.")
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        get_handle = ctypes.windll.kernel32.GetStdHandle
        get_handle.restype = wintypes.HANDLE
        for attribute, handle_id, mode, flags in (
            ("stdin", -10, "r", os.O_RDONLY),
            ("stdout", -11, "w", os.O_WRONLY),
            ("stderr", -12, "w", os.O_WRONLY),
        ):
            if getattr(sys, attribute) is None:
                handle = get_handle(handle_id)
                if not handle or handle == wintypes.HANDLE(-1).value:
                    raise SystemExit(f"Built-in MCP server has no {attribute} pipe.")
                stream = os.fdopen(msvcrt.open_osfhandle(handle, flags), mode, encoding="utf-8")
                setattr(sys, attribute, stream)
    import runpy
    script = Path(sys._MEIPASS) / "mcp_servers" / scripts[server]
    sys.argv = [str(script)]
    runpy.run_path(str(script), run_name="__main__")
    return True


if __name__ == "__main__" and _run_frozen_mcp():
    raise SystemExit(0)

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
_desktop_model_lock = threading.Lock()
MODEL_PORT = 8000
MODEL_HOST = "127.0.0.1"


def _headless():
    return os.getenv("ODYSSEUS_HEADLESS", "").strip().lower() in {"1", "true", "yes", "on"}


def _configure_desktop_auth():
    if not getattr(sys, "frozen", False) and os.getenv("ODYSSEUS_SOURCE_DESKTOP") != "1":
        return
    from dotenv import load_dotenv

    load_dotenv(encoding="utf-8-sig")
    if os.getenv("APP_BIND", "127.0.0.1").strip().lower() not in {
        "127.0.0.1", "::1", "localhost",
    }:
        return
    auth_setting = os.getenv("AUTH_ENABLED")
    if auth_setting is not None:
        if auth_setting.strip().lower() != "false":
            return
    else:
        from src.constants import AUTH_FILE

        if Path(AUTH_FILE).exists():
            return
        os.environ["AUTH_ENABLED"] = "false"
    os.environ["ODYSSEUS_DESKTOP_LOCAL"] = "1"


class DependencyStartupError(RuntimeError):
    """A required local service could not be made ready."""


class DefaultLocalModelNotFound(DependencyStartupError):
    """The optional default model is not present in the usual cache."""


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


def _find_local_model(selected_path=None):
    from src.desktop_setup import is_prohibited_desktop_model
    configured = selected_path or os.getenv("ODYSSEUS_LOCAL_MODEL")
    if not configured:
        from src.desktop_setup import DesktopSetupError, load_desktop_setup

        try:
            setup = load_desktop_setup()
        except DesktopSetupError as exc:
            raise DependencyStartupError(str(exc)) from exc
        if setup is None or setup.source != "local_file":
            raise DefaultLocalModelNotFound("No local model has been selected.")
        configured = setup.model_path
    model = Path(os.path.expandvars(configured)).expanduser()
    if is_prohibited_desktop_model(str(model)):
        raise DependencyStartupError("This model is not supported.")
    if model.suffix.lower() != ".gguf":
        raise DependencyStartupError("The selected local model must be a GGUF file.")
    if model.is_file():
        resolved = model.resolve()
        if is_prohibited_desktop_model(str(resolved)):
            raise DependencyStartupError("This model is not supported.")
        return resolved
    raise DependencyStartupError(f"The selected local model does not exist:\n{model}")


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

    from src.constants import DATA_DIR
    from src.windows_runtime import (
        RuntimeInstallError, installed_cpu_runtime, installed_vulkan_runtime,
    )

    runtime_root = Path(DATA_DIR).parent / "runtime"
    try:
        managed_vulkan = installed_vulkan_runtime(runtime_root)
        managed_cpu = installed_cpu_runtime(runtime_root)
    except RuntimeInstallError as exc:
        raise DependencyStartupError(str(exc)) from exc
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    candidates.extend([
        bundle_root / "llama" / "llama-server.exe",
        bundle_root / "llama-server.exe",
        Path(sys.executable).parent / "llama" / "llama-server.exe",
        Path(sys.executable).parent / "llama-server.exe",
        *([managed_vulkan] if managed_vulkan else []),
        *([managed_cpu] if managed_cpu else []),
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
        "Install the managed CPU or Vulkan GPU runtime in desktop setup, or set "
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
            aliases = model.get("aliases")
            if isinstance(aliases, list):
                ids.extend(alias for alias in aliases if isinstance(alias, str) and alias)
    return ids


def _matching_model_ids(expected, response):
    from src.desktop_setup import same_model_path
    if not isinstance(response, dict):
        return []
    records = response.get("data") or response.get("models") or []
    matched = []
    for record in records:
        ids = _model_ids({"data": [record]})
        if any(same_model_path(expected, model_id) for model_id in ids):
            matched.extend(ids)
    return matched


def _model_matches(expected, response):
    return bool(_matching_model_ids(expected, response))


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


def _verify_model_generation(model_ids, expected_model):
    from src.desktop_setup import same_model_path
    model_id = next(
        (value for value in model_ids
         if same_model_path(value, expected_model)),
        None,
    )
    if not model_id:
        raise DependencyStartupError(
            "The expected local model was listed as ready, but its model ID "
            "could not be used for a generation check."
        )
    try:
        result = _local_chat_completion(model_id)
    except (OSError, URLError, ValueError) as exc:
        raise DependencyStartupError(
            "The local model loaded, but its chat-completion readiness check failed:\n"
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
            "The local model loaded, but its chat-completion readiness check returned "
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
    ids = _matching_model_ids(expected_model, models)
    if ids:
        return "ready", ids
    return "wrong-model", _model_ids(models)


def _cookbook_model_status(expected_model, started_by_launcher):
    if started_by_launcher and (
        _llama_server_process is None or _llama_server_process.poll() is not None
    ):
        state, ids = "unavailable", []
    else:
        state, ids = _endpoint_state(expected_model)
    return {
        "model": expected_model.name,
        "status": {
            "ready": "ready",
            "loading": "loading",
            "unavailable": "stopped",
            "wrong-model": "wrong model",
        }[state],
        "base_url": f"http://{MODEL_HOST}:{MODEL_PORT}/v1",
        "started_by_launcher": started_by_launcher,
        "verified_model_ids": ids if state == "ready" else [],
    }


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


def ensure_local_model_server(start_timeout=None, *, model=None):
    """Start the configured local model and wait until it is ready."""
    global _llama_server_process, _llama_server_log, _llama_server_started_by_us
    model = model if model is not None else _find_local_model()
    state, model_ids = _endpoint_state(model)
    if state == "ready":
        _verify_model_generation(model_ids, model)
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
    ngl = "0" if executable.parent.name.endswith("-cpu") else "99"
    command = [
        str(executable),
        "--model", str(model),
        "--host", MODEL_HOST,
        "--port", port,
        "-ngl", ngl,
        "-c", "20000",
        "-np", "1",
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
            _verify_model_generation(model_ids, model)
            return False
        raise DependencyStartupError(
            f"Could not start llama-server.exe:\n{exc}\n\nLog file: {log_path}"
        ) from exc

    deadline = time.monotonic() + timeout
    while True:
        state, model_ids = _endpoint_state(model)
        if state == "ready":
            try:
                _verify_model_generation(model_ids, model)
            except DependencyStartupError:
                _stop_local_model_server()
                raise
            return True
        if _llama_server_process.poll() is not None:
            _stop_local_model_server()
            raise DependencyStartupError(
                "llama-server.exe exited before the local model became ready.\n\n"
                f"Review the startup log:\n{log_path}"
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _stop_local_model_server()
            raise DependencyStartupError(
                f"The local model did not become ready at {base} within {timeout:g} seconds.\n\n"
                f"Review the startup log:\n{log_path}"
            )
        time.sleep(min(1.0, remaining))


def _prepare_launcher_model():
    setting = os.getenv("ODYSSEUS_REQUIRE_LOCAL_MODEL")
    if os.name != "nt":
        return None, False, None
    desktop_launch = getattr(sys, "frozen", False) or os.getenv("ODYSSEUS_SOURCE_DESKTOP") == "1"
    if desktop_launch:
        from src.desktop_setup import DesktopSetupError, load_desktop_setup

        try:
            setup = load_desktop_setup()
        except DesktopSetupError as exc:
            raise DependencyStartupError(str(exc)) from exc
        if setup is None or setup.source != "local_file" or not setup.auto_start:
            return None, False, None
        model = _find_local_model(setup.model_path)
        return model, ensure_local_model_server(model=model), None
    if setting is not None and setting.strip().lower() in {
        "0", "false", "no", "off",
    }:
        return None, False, None
    if not os.getenv("ODYSSEUS_LOCAL_MODEL"):
        from src.desktop_setup import DesktopSetupError, load_desktop_setup

        try:
            setup = load_desktop_setup()
        except DesktopSetupError as exc:
            raise DependencyStartupError(str(exc)) from exc
        if setup is None or setup.source != "local_file" or not setup.auto_start:
            if setting is not None and (setup is None or setup.source != "local_file"):
                raise DefaultLocalModelNotFound("No local model has been selected.")
            return None, False, None
    model = _find_local_model()
    return model, ensure_local_model_server(model=model), None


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


def _start_desktop_model(app, model_path, auto_start):
    from src.desktop_setup import DesktopSetup, DesktopSetupError, same_model_path, validate_desktop_setup

    setup = validate_desktop_setup(DesktopSetup(
        source="local_file", model=model_path, model_path=model_path, auto_start=auto_start
    ))
    model = Path(setup.model_path)
    if not model.is_file():
        raise DesktopSetupError(f"The selected local model does not exist:\n{model}")
    model = model.resolve()
    setup = validate_desktop_setup(DesktopSetup(
        source="local_file", model=str(model), model_path=str(model), auto_start=auto_start
    ))
    with _desktop_model_lock:
        status = getattr(app.state, "launcher_model_status", None)
        if _llama_server_started_by_us and status:
            current = status()
            if not any(same_model_path(model, item) for item in current.get("verified_model_ids", [])):
                _stop_local_model_server()
                app.state.launcher_model_status = None
                app.state.desktop_pending_setup = None
        try:
            started = ensure_local_model_server(model=model)
        except DependencyStartupError as exc:
            raise DesktopSetupError(str(exc)) from exc
        started = started or _llama_server_started_by_us
        previous = getattr(app.state, "desktop_pending_setup", None)
        if not started and previous and previous[0].model_path == str(model):
            started = previous[1]
        app.state.launcher_model_status = lambda: _cookbook_model_status(model, started)
        app.state.desktop_pending_setup = (setup, started)
    return {"model": str(model), "started_by_launcher": started}


def _browse_desktop_model():
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        initial_dir = None
        try:
            from src.constants import DATA_DIR
            from src.desktop_local_models import huggingface_hub_dirs

            models_dir = Path(DATA_DIR).parent / "models"
            if models_dir.is_dir():
                initial_dir = str(models_dir)
            else:
                for hub in huggingface_hub_dirs():
                    if hub.is_dir():
                        initial_dir = str(hub)
                        break
        except Exception:
            initial_dir = None
        options = {"title": "Select a GGUF model", "filetypes": [("GGUF model", "*.gguf")]}
        if initial_dir:
            options["initialdir"] = initial_dir
        return filedialog.askopenfilename(**options)
    finally:
        root.destroy()


atexit.register(_stop_local_model_server)


def show_startup_error(error):
    message = f"Odysseus did not start because a required dependency is unavailable.\n\n{error}"
    if os.name == "nt" and not _headless():
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Odysseus startup check", 0x10)
    else:
        print(message, file=sys.stderr)


def show_startup_warning(message):
    if os.name == "nt" and not _headless():
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Odysseus model notice", 0x30)
    else:
        print(message, file=sys.stderr)


# If running from a frozen PyInstaller bundle, launch the splash screen IMMEDIATELY
if getattr(sys, 'frozen', False) and not _headless():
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
            tk.Label(splash_root, text="Starting Odysseus...", font=("Segoe UI", 10), bg="#1a1c23", fg="#d1d4e0").pack(pady=2)
            tk.Label(splash_root, text="Checking local services and the app.", font=("Segoe UI", 8, "italic"), bg="#1a1c23", fg="#5c6370").pack(pady=(12, 0))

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
        local_model, local_model_started, model_warning = _prepare_launcher_model()
    except DependencyStartupError as exc:
        close_splash()
        show_startup_error(exc)
        raise SystemExit(1)
    if model_warning:
        show_startup_warning(model_warning)

    _configure_desktop_auth()
    import uvicorn
    from app import app

    if os.getenv("ODYSSEUS_DESKTOP_LOCAL") == "1":
        app.state.desktop_start_model = lambda path, auto: _start_desktop_model(app, path, auto)
        app.state.desktop_browse_model = _browse_desktop_model
        app.state.desktop_stop_model = _stop_local_model_server

    if local_model is not None:
        app.state.launcher_model_status = lambda: _cookbook_model_status(
            local_model, local_model_started
        )

    bind_host = os.getenv("APP_BIND", "127.0.0.1")
    bind_port = int(os.getenv("APP_PORT", "7011"))
    url_host = f"[{bind_host}]" if ":" in bind_host else bind_host
    url = f"http://{url_host}:{bind_port}"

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
    if (getattr(sys, "frozen", False) or os.getenv("ODYSSEUS_SOURCE_DESKTOP") == "1") and not _headless():
        webbrowser.open(url)
        threading.Thread(target=setup_system_tray, args=(url,), daemon=True).start()
    server_thread.join()
