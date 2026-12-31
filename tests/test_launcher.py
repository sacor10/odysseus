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
    splash = source.index("if getattr(sys, 'frozen', False) and not _headless():")
    app_import = source.index("from app import app")
    assert freeze < splash < app_import


def test_null_writer():
    writer = NullWriter()
    # writing and flushing should not raise any exceptions
    writer.write("hello")
    writer.flush()
    assert writer.isatty() is False


def test_launcher_uses_verified_managed_runtime(monkeypatch, tmp_path):
    import launcher
    import src.constants
    import src.windows_runtime

    server = tmp_path / "runtime" / "llama-server.exe"
    server.parent.mkdir()
    server.write_bytes(b"server")
    monkeypatch.delenv("ODYSSEUS_LLAMA_SERVER", raising=False)
    monkeypatch.setattr(src.constants, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(src.windows_runtime, "installed_cpu_runtime", lambda root: server)
    monkeypatch.setattr(launcher.shutil, "which", lambda name: None)
    monkeypatch.setattr(launcher.Path, "home", lambda: tmp_path)

    assert launcher._find_llama_server() == server.resolve()


@pytest.mark.parametrize(
    ("auth_setting", "existing_auth", "bind", "expected"),
    [
        (None, False, "127.0.0.1", "false"),
        ("true", False, "127.0.0.1", "true"),
        ("false", False, "127.0.0.1", "false"),
        (None, True, "127.0.0.1", None),
        (None, False, "0.0.0.0", None),
    ],
)
def test_desktop_account_free_mode_is_limited_to_new_local_profiles(
    monkeypatch, tmp_path, auth_setting, existing_auth, bind, expected
):
    import launcher
    import src.constants
    import dotenv

    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda **kwargs: None)
    auth_file = tmp_path / "auth.json"
    if existing_auth:
        auth_file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(src.constants, "AUTH_FILE", str(auth_file))
    monkeypatch.setenv("APP_BIND", bind)
    monkeypatch.setenv("AUTH_ENABLED", "")
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "")
    monkeypatch.delenv("AUTH_ENABLED", raising=False)
    monkeypatch.delenv("ODYSSEUS_DESKTOP_LOCAL", raising=False)
    if auth_setting is not None:
        monkeypatch.setenv("AUTH_ENABLED", auth_setting)

    launcher._configure_desktop_auth()

    assert os.getenv("AUTH_ENABLED") == expected
    assert os.getenv("ODYSSEUS_DESKTOP_LOCAL") == ("1" if expected == "false" else None)


def test_source_desktop_mode_is_explicit(monkeypatch, tmp_path):
    import launcher
    import src.constants
    import dotenv

    monkeypatch.setattr(launcher.sys, "frozen", False, raising=False)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(src.constants, "AUTH_FILE", str(tmp_path / "auth.json"))
    monkeypatch.setenv("APP_BIND", "127.0.0.1")
    monkeypatch.setenv("AUTH_ENABLED", "")
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "")
    monkeypatch.setenv("ODYSSEUS_SOURCE_DESKTOP", "")
    monkeypatch.delenv("AUTH_ENABLED", raising=False)
    monkeypatch.delenv("ODYSSEUS_DESKTOP_LOCAL", raising=False)
    monkeypatch.delenv("ODYSSEUS_SOURCE_DESKTOP", raising=False)
    launcher._configure_desktop_auth()
    assert os.getenv("AUTH_ENABLED") is None
    monkeypatch.setenv("ODYSSEUS_SOURCE_DESKTOP", "1")
    launcher._configure_desktop_auth()
    assert os.getenv("AUTH_ENABLED") == "false"
    assert os.getenv("ODYSSEUS_DESKTOP_LOCAL") == "1"


def test_frozen_mcp_bootstrap_rejects_unknown_server(monkeypatch):
    import launcher
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "argv", ["Odysseus.exe", "--builtin-mcp", "unknown"])
    with pytest.raises(SystemExit, match="Unknown built-in"):
        launcher._run_frozen_mcp()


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


def test_model_match_accepts_gguf_path_from_llama_cpp(tmp_path):
    model = tmp_path / "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
    response = {
        "data": [{"id": str(model), "object": "model"}],
    }

    assert _model_matches(model, response)


def test_model_match_requires_exact_path_even_for_same_basename(tmp_path):
    selected = tmp_path / "selected" / "model.gguf"
    other = tmp_path / "other" / "model.gguf"
    assert not _model_matches(selected, {"data": [{"id": str(other)}]})
    assert not _model_matches(selected, {"data": [{"id": "model.gguf"}]})
    assert _model_matches(selected, {"data": [{"id": "alias", "aliases": [str(selected)]}]})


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
    verify.assert_called_once_with([str(model)], model)
    popen.assert_not_called()


def test_model_generation_readiness_requires_nonempty_completion(monkeypatch, tmp_path):
    completion = mock.Mock(return_value={
        "choices": [{"message": {"content": "ready"}}],
    })
    monkeypatch.setattr("launcher._local_chat_completion", completion)

    model = tmp_path / "model.gguf"
    _verify_model_generation([str(model)], model)
    completion.assert_called_once_with(str(model))


def test_model_generation_readiness_rejects_empty_completion(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "launcher._local_chat_completion",
        lambda model_id: {"choices": [{"message": {"content": ""}}]},
    )

    with pytest.raises(DependencyStartupError, match="no response text"):
        model = tmp_path / "model.gguf"
        _verify_model_generation([str(model)], model)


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
    assert command[command.index("-np") + 1] == "1"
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


@pytest.mark.parametrize(
    ("endpoint_state", "expected_status"),
    [("ready", "ready"), ("loading", "loading"), ("unavailable", "stopped"),
     ("wrong-model", "wrong model")],
)
def test_cookbook_reports_actual_reused_model_status(monkeypatch, tmp_path, endpoint_state, expected_status):
    from launcher import _cookbook_model_status

    model = tmp_path / "model.gguf"
    monkeypatch.setattr("launcher._endpoint_state", lambda expected: (endpoint_state, []))
    status = _cookbook_model_status(model, False)

    assert status == {
        "model": "model.gguf",
        "status": expected_status,
        "base_url": "http://127.0.0.1:8000/v1",
        "started_by_launcher": False,
        "verified_model_ids": [],
    }


def test_cookbook_does_not_report_replacement_server_as_launcher_owned(monkeypatch, tmp_path):
    from launcher import _cookbook_model_status

    process = mock.Mock()
    process.poll.return_value = 1
    monkeypatch.setattr("launcher._llama_server_process", process)
    probe = mock.Mock(return_value=("ready", []))
    monkeypatch.setattr("launcher._endpoint_state", probe)

    assert _cookbook_model_status(tmp_path / "model.gguf", True)["status"] == "stopped"
    probe.assert_not_called()


def test_ensure_local_model_server_reports_missing_model(monkeypatch):
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    monkeypatch.setattr("src.desktop_setup.load_desktop_setup", lambda: None)

    with pytest.raises(DependencyStartupError, match="No local model has been selected"):
        ensure_local_model_server()


def test_default_missing_model_does_not_block_windows_startup(monkeypatch, tmp_path):
    import launcher
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv, path=os.path))
    monkeypatch.delenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    monkeypatch.setattr("src.desktop_setup.load_desktop_setup", lambda: None)
    start = mock.Mock()
    monkeypatch.setattr(launcher, "ensure_local_model_server", start)

    model, started, warning = launcher._prepare_launcher_model()

    assert model is None and not started
    assert warning is None
    start.assert_not_called()


def test_explicitly_required_missing_model_still_blocks_startup(monkeypatch, tmp_path):
    import launcher
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv, path=os.path))
    monkeypatch.setenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", "1")
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    monkeypatch.setattr("src.desktop_setup.load_desktop_setup", lambda: None)

    with pytest.raises(DependencyStartupError, match="No local model has been selected"):
        launcher._prepare_launcher_model()


def test_invalid_explicit_model_path_is_not_silently_ignored(monkeypatch, tmp_path):
    import launcher
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv, path=os.path))
    monkeypatch.delenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", raising=False)
    monkeypatch.setenv("ODYSSEUS_LOCAL_MODEL", str(tmp_path / "missing.gguf"))

    with pytest.raises(DependencyStartupError, match="does not exist"):
        launcher._prepare_launcher_model()


def test_explicitly_selected_model_is_started_when_enabled(monkeypatch, tmp_path):
    import launcher
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv, path=os.path))
    monkeypatch.delenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    model = tmp_path / "model.gguf"
    monkeypatch.setattr(
        "src.desktop_setup.load_desktop_setup",
        lambda: SimpleNamespace(source="local_file", auto_start=True),
    )
    monkeypatch.setattr(launcher, "_find_local_model", lambda: model)
    start = mock.Mock(return_value=True)
    monkeypatch.setattr(launcher, "ensure_local_model_server", start)

    assert launcher._prepare_launcher_model() == (model, True, None)
    start.assert_called_once_with(model=model)


def test_disabled_local_model_startup_does_not_probe(monkeypatch):
    import launcher
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv))
    monkeypatch.setenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", "0")
    find = mock.Mock()
    monkeypatch.setattr(launcher, "_find_local_model", find)

    assert launcher._prepare_launcher_model() == (None, False, None)
    find.assert_not_called()


def test_installed_model_is_not_discovered_without_explicit_selection(monkeypatch, tmp_path):
    import launcher
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv))
    monkeypatch.delenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    monkeypatch.setattr("launcher.Path.home", lambda: tmp_path)
    directory = tmp_path / ".odysseus" / "models" / "example"
    directory.mkdir(parents=True)
    model = directory / "example-00001-of-00002.gguf"
    model.write_bytes(b"first")
    (directory / "example-00002-of-00002.gguf").write_bytes(b"second")
    monkeypatch.setattr("src.desktop_setup.load_desktop_setup", lambda: None)
    start = mock.Mock()
    monkeypatch.setattr(launcher, "ensure_local_model_server", start)

    with pytest.raises(launcher.DefaultLocalModelNotFound, match="No local model"):
        launcher._find_local_model()
    assert launcher._prepare_launcher_model() == (None, False, None)
    start.assert_not_called()


def test_selected_model_is_not_started_when_auto_start_is_disabled(monkeypatch):
    import launcher
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv))
    monkeypatch.delenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    monkeypatch.setattr(
        "src.desktop_setup.load_desktop_setup",
        lambda: SimpleNamespace(source="local_file", auto_start=False),
    )
    start = mock.Mock()
    monkeypatch.setattr(launcher, "ensure_local_model_server", start)

    assert launcher._prepare_launcher_model() == (None, False, None)
    start.assert_not_called()


def test_persisted_selection_starts_only_the_chosen_file(monkeypatch, tmp_path):
    import launcher
    from src.desktop_setup import DesktopSetup, load_desktop_setup, save_desktop_setup
    from types import SimpleNamespace

    model = tmp_path / "chosen.gguf"
    model.write_bytes(b"model")
    (tmp_path / "other.gguf").write_bytes(b"model")
    save_desktop_setup(
        DesktopSetup(source="local_file", model="chosen", model_path=str(model), auto_start=True),
        tmp_path,
    )
    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv, path=os.path))
    monkeypatch.delenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    monkeypatch.setattr("src.desktop_setup.load_desktop_setup", lambda: load_desktop_setup(tmp_path))
    start = mock.Mock(return_value=True)
    monkeypatch.setattr(launcher, "ensure_local_model_server", start)

    assert launcher._prepare_launcher_model() == (model.resolve(), True, None)
    start.assert_called_once_with(model=model.resolve())


def test_external_selection_does_not_start_a_local_server(monkeypatch):
    import launcher
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv))
    monkeypatch.delenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    monkeypatch.setattr(
        "src.desktop_setup.load_desktop_setup",
        lambda: SimpleNamespace(source="cloud", auto_start=False),
    )
    start = mock.Mock()
    monkeypatch.setattr(launcher, "ensure_local_model_server", start)

    assert launcher._prepare_launcher_model() == (None, False, None)
    start.assert_not_called()


def test_invalid_saved_setup_stops_with_an_error(monkeypatch):
    import launcher
    from src.desktop_setup import DesktopSetupError
    from types import SimpleNamespace

    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv))
    monkeypatch.delenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("ODYSSEUS_LOCAL_MODEL", raising=False)
    monkeypatch.setattr(
        "src.desktop_setup.load_desktop_setup",
        mock.Mock(side_effect=DesktopSetupError("Invalid setup")),
    )

    with pytest.raises(DependencyStartupError, match="Invalid setup"):
        launcher._prepare_launcher_model()


@pytest.mark.parametrize("filename", ["Qwen.gguf", "QwQ-32B.gguf", "QvQ-72B.gguf"])
def test_explicit_disallowed_model_does_not_start(monkeypatch, tmp_path, filename):
    import launcher

    model = tmp_path / filename
    model.write_bytes(b"model")
    monkeypatch.setenv("ODYSSEUS_LOCAL_MODEL", str(model))
    with pytest.raises(DependencyStartupError, match="not supported"):
        launcher._find_local_model()


def test_desktop_startup_ignores_legacy_model_environment_without_choice(monkeypatch):
    from types import SimpleNamespace
    import launcher

    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv, path=os.path))
    monkeypatch.setenv("ODYSSEUS_LOCAL_MODEL", "old-model.gguf")
    monkeypatch.setenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", "true")
    monkeypatch.setattr("src.desktop_setup.load_desktop_setup", lambda: None)
    start = mock.Mock()
    monkeypatch.setattr(launcher, "ensure_local_model_server", start)
    assert launcher._prepare_launcher_model() == (None, False, None)
    start.assert_not_called()


def test_desktop_startup_uses_saved_choice_instead_of_legacy_environment(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import launcher
    from src.desktop_setup import DesktopSetup

    chosen = tmp_path / "chosen.gguf"
    chosen.touch()
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher, "os", SimpleNamespace(name="nt", getenv=os.getenv, path=os.path))
    monkeypatch.setenv("ODYSSEUS_LOCAL_MODEL", str(tmp_path / "old.gguf"))
    monkeypatch.setenv("ODYSSEUS_REQUIRE_LOCAL_MODEL", "false")
    monkeypatch.setattr("src.desktop_setup.load_desktop_setup", lambda: DesktopSetup(
        source="local_file", model=str(chosen), model_path=str(chosen), auto_start=True,
    ))
    start = mock.Mock(return_value=True)
    monkeypatch.setattr(launcher, "ensure_local_model_server", start)
    assert launcher._prepare_launcher_model() == (chosen.resolve(), True, None)
    start.assert_called_once_with(model=chosen.resolve())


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

    assert main.index("_acquire_single_instance()") < main.index("_prepare_launcher_model()")
    assert main.index("_prepare_launcher_model()") < main.index("from app import app")
    assert main.index("_wait_for_odysseus(url, server_thread)") < main.index("webbrowser.open(url)")


def test_windows_bundle_documents_local_model_dependencies():
    readme = Path("README-WINDOWS-LOCAL-MISTRAL.md").read_text(encoding="utf-8")
    assert "llama-server.exe" in readme
    assert "GGUF" in readme
    assert "starts without a local model" in readme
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
    # ctypes.WinDLL only exists on Windows; the test simulates os.name == "nt",
    # so create the attribute when running the suite on Linux/macOS.
    monkeypatch.setattr("ctypes.WinDLL", lambda *args, **kwargs: kernel32, raising=False)
    monkeypatch.setattr("ctypes.get_last_error", lambda: 183, raising=False)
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


def test_headless_mode_is_explicit(monkeypatch):
    import launcher

    monkeypatch.delenv("ODYSSEUS_HEADLESS", raising=False)
    assert not launcher._headless()
    monkeypatch.setenv("ODYSSEUS_HEADLESS", "1")
    assert launcher._headless()
def test_desktop_start_keeps_selection_pending_until_registration(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import launcher
    model = tmp_path / "model.gguf"
    model.touch()
    events = []
    monkeypatch.setattr(launcher, "ensure_local_model_server", lambda **kwargs: events.append("start") or True)
    app = SimpleNamespace(state=SimpleNamespace())
    launcher._start_desktop_model(app, str(model), True)
    assert events == ["start"]
    assert app.state.desktop_pending_setup[0].model_path == str(model.resolve())
    assert callable(app.state.launcher_model_status)


def test_desktop_retry_preserves_process_ownership(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import launcher
    model = tmp_path / "model.gguf"
    model.touch()
    results = iter([True, False])
    monkeypatch.setattr(launcher, "ensure_local_model_server", lambda **kwargs: next(results))
    app = SimpleNamespace(state=SimpleNamespace())
    launcher._start_desktop_model(app, str(model), True)
    launcher._start_desktop_model(app, str(model), True)
    assert app.state.desktop_pending_setup[1] is True


def test_desktop_switches_owned_server_for_different_path_with_same_name(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import launcher

    old_model = tmp_path / "old" / "model.gguf"
    new_model = tmp_path / "new" / "model.gguf"
    old_model.parent.mkdir()
    new_model.parent.mkdir()
    old_model.touch()
    new_model.touch()
    app = SimpleNamespace(state=SimpleNamespace(
        launcher_model_status=lambda: {"verified_model_ids": [str(old_model)]},
    ))
    stopped = []
    monkeypatch.setattr(launcher, "_llama_server_started_by_us", True)
    monkeypatch.setattr(launcher, "_stop_local_model_server", lambda: stopped.append(True))
    monkeypatch.setattr(launcher, "ensure_local_model_server", lambda **kwargs: True)
    launcher._start_desktop_model(app, str(new_model), True)
    assert stopped == [True]


def test_find_llama_server_prefers_managed_vulkan_over_cpu(monkeypatch, tmp_path):
    import launcher
    import src.constants
    import src.windows_runtime

    monkeypatch.delenv("ODYSSEUS_LLAMA_SERVER", raising=False)
    monkeypatch.setattr(src.constants, "DATA_DIR", str(tmp_path / "data"))
    vulkan = tmp_path / "runtime" / "llama-b13584-vulkan" / "llama-server.exe"
    cpu = tmp_path / "runtime" / "llama-b13584-cpu" / "llama-server.exe"
    vulkan.parent.mkdir(parents=True)
    cpu.parent.mkdir(parents=True)
    vulkan.write_bytes(b"vulkan")
    cpu.write_bytes(b"cpu")
    monkeypatch.setattr(src.windows_runtime, "installed_vulkan_runtime", lambda root: vulkan)
    monkeypatch.setattr(src.windows_runtime, "installed_cpu_runtime", lambda root: cpu)
    monkeypatch.setattr(launcher.Path, "home", lambda: tmp_path / "empty-home")
    assert launcher._find_llama_server() == vulkan.resolve()


@pytest.mark.parametrize(
    ("runtime_dir", "expected_ngl"),
    [("llama-b13584-cpu", "0"), ("llama-b13584-vulkan", "99")],
)
def test_ensure_local_model_server_sets_ngl_for_managed_runtime(monkeypatch, tmp_path, runtime_dir, expected_ngl):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    server = tmp_path / runtime_dir / "llama-server.exe"
    server.parent.mkdir(parents=True)
    server.write_bytes(b"exe")
    monkeypatch.setattr("launcher._find_local_model", lambda: model)
    monkeypatch.setattr("launcher._find_llama_server", lambda: server)
    monkeypatch.setattr("launcher._server_log_path", lambda: tmp_path / "llama.log")
    monkeypatch.setattr(
        "launcher._endpoint_state",
        mock.Mock(side_effect=[("unavailable", []), ("ready", [str(model)])]),
    )
    monkeypatch.setattr("launcher._verify_model_generation", mock.Mock())
    process = mock.Mock()
    process.poll.return_value = None
    popen = mock.Mock(return_value=process)
    monkeypatch.setattr("launcher.subprocess.Popen", popen)
    monkeypatch.setattr("launcher.time.sleep", lambda _: None)

    assert ensure_local_model_server(start_timeout=1) is True
    command = popen.call_args[0][0]
    assert command[command.index("-ngl") + 1] == expected_ngl
    from launcher import _stop_local_model_server
    _stop_local_model_server()
