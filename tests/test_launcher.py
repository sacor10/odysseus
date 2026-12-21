# tests/test_launcher.py
import sys
import os
import subprocess
from pathlib import Path
from unittest import mock
import pytest

from launcher import (
    DependencyStartupError,
    NullWriter,
    create_tray_image,
    ensure_local_model_server,
    _model_matches,
    _verify_model_generation,
    on_open_browser,
    on_exit,
    _wait_for_odysseus,
)


def test_frozen_multiprocessing_bootstrap_precedes_gui_and_app_imports():
    source = Path("launcher.py").read_text(encoding="utf-8")

    freeze = source.index("multiprocessing.freeze_support()")
    splash = source.index("if getattr(sys, 'frozen', False):")
    app_import = source.index("from app import app")
    assert freeze < splash < app_import


def test_null_writer():
    writer = NullWriter()
    # writing and flushing should not raise any exceptions
    writer.write("hello")
    writer.flush()
    assert writer.isatty() is False


def test_create_tray_image():
    try:
        from PIL import Image
        img = create_tray_image()
        assert isinstance(img, Image.Image)
        assert img.size == (64, 64)
    except ImportError:
        pytest.skip("Pillow/PIL not installed in test environment")


def test_on_open_browser():
    with mock.patch("webbrowser.open") as mock_open:
        icon_mock = mock.Mock()
        item_mock = mock.Mock()
        url = "http://127.0.0.1:7000"
        on_open_browser(icon_mock, item_mock, url)
        mock_open.assert_called_once_with(url)


def test_on_exit():
    with mock.patch("os._exit") as mock_exit:
        icon_mock = mock.Mock()
        item_mock = mock.Mock()
        on_exit(icon_mock, item_mock)
        icon_mock.stop.assert_called_once()
        mock_exit.assert_called_once_with(0)


def test_model_match_accepts_gguf_path_from_llama_cpp():
    model = Path(r"C:\models\Ministral-3-14B-Instruct-2512-Q4_K_M.gguf")
    response = {
        "data": [{"id": str(model), "object": "model"}],
    }

    assert _model_matches(model, response)


def test_ensure_local_model_server_reuses_ready_expected_model(monkeypatch, tmp_path):
    model = tmp_path / "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr("launcher._find_local_model", lambda: model)
    monkeypatch.setattr(
        "launcher._endpoint_state",
        lambda expected: ("ready", [str(expected)]),
    )
    verify = mock.Mock()
    monkeypatch.setattr("launcher._verify_model_generation", verify)
    popen = mock.Mock()
    monkeypatch.setattr("launcher.subprocess.Popen", popen)

    assert ensure_local_model_server() is False
    verify.assert_called_once_with([str(model)])
    popen.assert_not_called()


def test_model_generation_readiness_requires_nonempty_completion(monkeypatch):
    completion = mock.Mock(return_value={
        "choices": [{"message": {"content": "ready"}}],
    })
    monkeypatch.setattr("launcher._local_chat_completion", completion)

    _verify_model_generation(["C:/models/Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"])
    completion.assert_called_once_with(
        "C:/models/Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
    )


def test_model_generation_readiness_rejects_empty_completion(monkeypatch):
    monkeypatch.setattr(
        "launcher._local_chat_completion",
        lambda model_id: {"choices": [{"message": {"content": ""}}]},
    )

    with pytest.raises(DependencyStartupError, match="no response text"):
        _verify_model_generation(["C:/models/Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"])


def test_ensure_local_model_server_rejects_ready_api_without_generation(monkeypatch, tmp_path):
    model = tmp_path / "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr("launcher._find_local_model", lambda: model)
    monkeypatch.setattr(
        "launcher._endpoint_state",
        lambda expected: ("ready", [str(expected)]),
    )
    monkeypatch.setattr(
        "launcher._verify_model_generation",
        mock.Mock(side_effect=DependencyStartupError("generation failed")),
    )

    with pytest.raises(DependencyStartupError, match="generation failed"):
        ensure_local_model_server()


def test_ensure_local_model_server_stops_new_server_if_generation_fails(monkeypatch, tmp_path):
    model = tmp_path / "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
    model.write_bytes(b"gguf")
    server = tmp_path / "llama-server.exe"
    server.write_bytes(b"exe")
    monkeypatch.setattr("launcher._find_local_model", lambda: model)
    monkeypatch.setattr("launcher._find_llama_server", lambda: server)
    monkeypatch.setattr("launcher._server_log_path", lambda: tmp_path / "llama.log")
    monkeypatch.setattr(
        "launcher._endpoint_state",
        mock.Mock(side_effect=[("unavailable", []), ("ready", [str(model)])]),
    )
    monkeypatch.setattr(
        "launcher._verify_model_generation",
        mock.Mock(side_effect=DependencyStartupError("generation failed")),
    )
    process = mock.Mock()
    process.poll.return_value = None
    monkeypatch.setattr("launcher.subprocess.Popen", mock.Mock(return_value=process))

    with pytest.raises(DependencyStartupError, match="generation failed"):
        ensure_local_model_server(start_timeout=1)
    process.terminate.assert_called_once()


def test_ensure_local_model_server_launches_cuda_server_and_waits(monkeypatch, tmp_path):
    model = tmp_path / "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
    model.write_bytes(b"gguf")
    server = tmp_path / "llama-server.exe"
    server.write_bytes(b"exe")
    monkeypatch.setattr("launcher._find_local_model", lambda: model)
    monkeypatch.setattr("launcher._find_llama_server", lambda: server)
    monkeypatch.setattr("launcher._server_log_path", lambda: tmp_path / "llama.log")
    monkeypatch.setattr(
        "launcher._endpoint_state",
        mock.Mock(side_effect=[("unavailable", []), ("loading", []), ("ready", [str(model)])]),
    )
    monkeypatch.setattr("launcher._verify_model_generation", mock.Mock())
    process = mock.Mock()
    process.poll.return_value = None
    popen = mock.Mock(return_value=process)
    monkeypatch.setattr("launcher.subprocess.Popen", popen)
    monkeypatch.setattr("launcher.time.sleep", lambda _: None)

    assert ensure_local_model_server(start_timeout=1) is True
    args, kwargs = popen.call_args
    command = args[0]
    assert command[0] == str(server)
    assert command[command.index("--model") + 1] == str(model)
    assert command[command.index("--host") + 1] == "127.0.0.1"
    assert kwargs["env"]["CUDA_VISIBLE_DEVICES"] == "0"
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert kwargs["stdout"].name.endswith("llama.log")
    from launcher import _stop_local_model_server
    _stop_local_model_server()


def test_ensure_local_model_server_rejects_wrong_model_on_port(monkeypatch, tmp_path):
    model = tmp_path / "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr("launcher._find_local_model", lambda: model)
    monkeypatch.setattr(
        "launcher._endpoint_state",
        lambda expected: ("wrong-model", ["mistral-unrelated"]),
    )
    popen = mock.Mock()
    monkeypatch.setattr("launcher.subprocess.Popen", popen)

    with pytest.raises(DependencyStartupError, match="different model"):
        ensure_local_model_server()
    popen.assert_not_called()


def test_ensure_local_model_server_reports_missing_model(monkeypatch):
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    monkeypatch.setattr("launcher.Path.home", lambda: Path("Z:/no-model"))

    with pytest.raises(DependencyStartupError, match="GGUF model was not found"):
        ensure_local_model_server()


def test_wait_for_odysseus_requires_the_ui_page(monkeypatch):
    monkeypatch.setattr("launcher._local_page_ready", lambda url, timeout: True)
    assert _wait_for_odysseus("http://127.0.0.1:7011", mock.Mock(is_alive=lambda: True))


def test_wait_for_odysseus_does_not_report_unhealthy_backend_ready(monkeypatch):
    monkeypatch.setattr(
        "launcher._local_page_ready",
        mock.Mock(side_effect=OSError("connection refused")),
    )
    monkeypatch.setattr("launcher.time.sleep", lambda _: None)

    assert not _wait_for_odysseus(
        "http://127.0.0.1:7011",
        mock.Mock(is_alive=lambda: True),
        timeout=0,
    )


def test_wait_for_odysseus_retries_until_the_ui_is_served(monkeypatch):
    monotonic = mock.Mock(side_effect=[0, 0, 0])
    monkeypatch.setattr("launcher.time.monotonic", monotonic)
    monkeypatch.setattr("launcher.time.sleep", lambda _: None)
    monkeypatch.setattr(
        "launcher._local_page_ready",
        mock.Mock(side_effect=[False, True]),
    )

    assert _wait_for_odysseus(
        "http://127.0.0.1:7011",
        mock.Mock(is_alive=lambda: True),
        timeout=1,
    )


def test_launcher_starts_model_before_app_and_waits_for_app_health_before_browser():
    source = Path("launcher.py").read_text(encoding="utf-8")
    main = source.rsplit('if __name__ == "__main__":', 1)[1]

    assert main.index("_acquire_single_instance()") < main.index("ensure_local_model_server()")
    assert main.index("ensure_local_model_server()") < main.index("from app import app")
    assert main.index("_wait_for_odysseus(url, server_thread)") < main.index("webbrowser.open(url)")


def test_windows_bundle_documents_local_model_dependencies():
    readme = Path("README-WINDOWS-LOCAL-MISTRAL.md").read_text(encoding="utf-8")
    assert "llama-server.exe" in readme
    assert "GGUF" in readme
    assert "without opening the Odysseus UI" in readme
    assert "one-file" in readme


def test_local_model_server_error_does_not_open_odysseus():
    source = Path("launcher.py").read_text(encoding="utf-8")
    main = source.rsplit('if __name__ == "__main__":', 1)[1]

    error_handler = main.index("except DependencyStartupError as exc:")
    app_import = main.index("from app import app")
    assert error_handler < app_import
    assert main.index("raise SystemExit(1)", error_handler) < app_import


def test_single_instance_lock_rejects_existing_launcher(monkeypatch):
    import ctypes

    class FakeFunction:
        def __init__(self, result):
            self.result = result

        def __call__(self, *args):
            return self.result

    close_handle = mock.Mock()
    kernel32 = mock.Mock()
    kernel32.CreateMutexW = FakeFunction(123)
    kernel32.CloseHandle = close_handle
    monkeypatch.setattr("ctypes.WinDLL", lambda *args, **kwargs: kernel32)
    monkeypatch.setattr("ctypes.get_last_error", lambda: 183)
    monkeypatch.setattr("launcher.os.name", "nt")
    monkeypatch.setattr("launcher._instance_mutex_handle", None)

    from launcher import _acquire_single_instance
    assert _acquire_single_instance() is False
    close_handle.assert_called_once_with(123)


def test_server_spawn_is_hidden_from_windows_desktop():
    source = Path("launcher.py").read_text(encoding="utf-8")
    assert 'creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)' in source


def test_standalone_launcher_does_not_start_ollama():
    source = Path("launcher.py").read_text(encoding="utf-8").lower()
    assert "ollama" not in source


def test_windows_bundle_collects_lazy_caldav_modules():
    build_script = Path("build-windows-portable.ps1").read_text(encoding="utf-8")

    assert "--collect-all caldav" in build_script
    assert "--onefile" in build_script
    assert "Remove-Item -Recurse -Force build, dist" not in build_script
