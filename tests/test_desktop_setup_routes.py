from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import routes.desktop_setup_routes as setup_routes
from core.middleware import DesktopLocalBoundaryMiddleware
from src.desktop_setup import DesktopSetup, DesktopSetupError


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.setattr(setup_routes, "DATA_DIR", str(tmp_path / "data"))
    app = FastAPI()
    app.include_router(setup_routes.router)
    app.add_middleware(DesktopLocalBoundaryMiddleware)
    with TestClient(app, base_url="http://127.0.0.1:7011", client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def test_runtime_requires_explicit_boolean_consent(client, monkeypatch):
    calls = []
    monkeypatch.setattr(setup_routes, "install_cpu_runtime", lambda path: calls.append(("cpu", path)) or Path("server.exe"))
    monkeypatch.setattr(setup_routes, "install_vulkan_runtime", lambda path: calls.append(("vulkan", path)) or Path("vulkan-server.exe"))
    assert client.post("/api/desktop/setup/runtime", json={"consent": False}).status_code == 400
    assert client.post("/api/desktop/setup/runtime", json={"consent": False, "variant": "vulkan"}).status_code == 400
    assert client.post("/api/desktop/setup/runtime", json={"consent": "true"}).status_code == 422
    assert client.post("/api/desktop/setup/runtime", json={"consent": True, "variant": "cuda"}).status_code == 422
    assert calls == []
    cpu_response = client.post("/api/desktop/setup/runtime", json={"consent": True})
    assert cpu_response.status_code == 200
    assert cpu_response.json()["variant"] == "cpu"
    vulkan_response = client.post("/api/desktop/setup/runtime", json={"consent": True, "variant": "vulkan"})
    assert vulkan_response.status_code == 200
    assert vulkan_response.json()["variant"] == "vulkan"
    assert [c[0] for c in calls] == ["cpu", "vulkan"]


def test_setup_status_reports_hardware_and_recommended_runtime(client, monkeypatch):
    monkeypatch.setattr(setup_routes, "load_desktop_setup", lambda: None)
    monkeypatch.setattr(setup_routes, "installed_vulkan_runtime", lambda root: Path("vk/llama-server.exe"))
    monkeypatch.setattr(setup_routes, "installed_cpu_runtime", lambda root: None)
    monkeypatch.setattr(
        setup_routes, "detect_windows_hardware",
        lambda models_dir: {
            "ram_gb": 32.0, "gpu_name": "Test GPU", "gpu_vram_gb": 12.0,
            "gpu_detected": True, "vulkan_recommended": True, "free_disk_gb": 100.0,
        },
    )
    response = client.get("/api/desktop/setup")
    assert response.status_code == 200
    body = response.json()
    assert body["runtime_installed"] is True
    assert body["installed_runtimes"] == ["vulkan"]
    assert body["recommended_runtime"] == "vulkan"
    assert body["hardware"]["gpu_name"] == "Test GPU"
    assert body["models_dir"].endswith("models")


def test_setup_endpoints_reject_cross_origin_and_non_desktop(client, monkeypatch):
    response = client.post("/api/desktop/setup/runtime", json={"consent": True}, headers={"Origin": "https://example.com"})
    assert response.status_code == 403
    monkeypatch.delenv("ODYSSEUS_DESKTOP_LOCAL")
    assert client.get("/api/desktop/setup").status_code == 403


def test_model_download_requires_consent_before_network(client, monkeypatch):
    import src.desktop_download
    calls = []
    monkeypatch.setattr(src.desktop_download, "download_public_model", lambda *args: calls.append(args))
    payload = {"repo_id": "owner/model", "revision": "rev", "filename": "model.gguf", "consent": False}
    assert client.post("/api/desktop/setup/download", json=payload).status_code == 400
    assert calls == []


def test_desktop_cookbook_route_returns_filtered_models(client, monkeypatch):
    import src.desktop_download

    seen = {}

    def fake_search(search="", sort="trending", limit=30, hardware=None):
        seen["args"] = (search, sort, limit, hardware)
        return {
            "models": [{"repository": "bartowski/Mistral-Nemo-Instruct-2407-GGUF", "fit": "gpu", "params_b": 12.0}],
            "hardware": hardware,
        }

    monkeypatch.setattr(src.desktop_download, "search_public_gguf_models", fake_search)
    response = client.get("/api/desktop/setup/cookbook?search=mistral&sort=downloads&limit=12")
    assert response.status_code == 200
    body = response.json()
    assert body["models"][0]["repository"] == "bartowski/Mistral-Nemo-Instruct-2407-GGUF"
    assert seen["args"][:3] == ("mistral", "downloads", 12)
    assert isinstance(seen["args"][3], dict)

    monkeypatch.delenv("ODYSSEUS_DESKTOP_LOCAL")
    assert client.get("/api/desktop/setup/cookbook").status_code == 403


def test_local_selection_surfaces_failures(client):
    def fail(path, auto_start):
        raise DesktopSetupError("model not ready")
    client.app.state.desktop_start_model = fail
    response = client.post("/api/desktop/setup/local-model", json={"model_path": "x", "auto_start": True})
    assert response.status_code == 503
    assert response.json()["detail"] == "model not ready"


def test_auto_start_can_be_changed_for_selected_local_file(client, monkeypatch, tmp_path):
    path = str(tmp_path / "model.gguf")
    setup = DesktopSetup(source="local_file", model=path, model_path=path, auto_start=True)
    saved = []
    monkeypatch.setattr(setup_routes, "load_desktop_setup", lambda: setup)
    monkeypatch.setattr(setup_routes, "save_desktop_setup", saved.append)
    response = client.post("/api/desktop/setup/auto-start", json={"auto_start": False})
    assert response.status_code == 200
    assert saved[0].auto_start is False
    assert saved[0].model_path == path
    monkeypatch.setattr(setup_routes, "load_desktop_setup", lambda: DesktopSetup(
        source="cloud", endpoint_id="e", model="m",
    ))
    assert client.post("/api/desktop/setup/auto-start", json={"auto_start": True}).status_code == 409


def test_local_completion_requires_verified_matching_endpoint(client, monkeypatch, tmp_path):
    import src.endpoint_resolver
    import src.settings

    model_path = str(tmp_path / "model.gguf")
    client.app.state.desktop_pending_setup = (
        DesktopSetup(source="local_file", model=model_path, model_path=model_path, auto_start=True), True
    )
    client.app.state.launcher_model_status = lambda: {
        "status": "ready", "base_url": "http://127.0.0.1:8000/v1", "verified_model_ids": [model_path],
    }
    route = ["http://127.0.0.1:9999/v1/chat/completions", model_path, {}]
    monkeypatch.setattr(src.endpoint_resolver, "resolve_endpoint_by_id", lambda *args, **kwargs: route)
    events = []
    monkeypatch.setattr(src.settings, "load_settings", lambda: {})
    monkeypatch.setattr(src.settings, "save_settings", lambda value: events.append(("settings", value)))
    monkeypatch.setattr(setup_routes, "save_desktop_setup", lambda value: events.append(("setup", value)))
    payload = {"endpoint_id": "local", "model": model_path}
    assert client.post("/api/desktop/setup/complete-local", json={
        **payload, "model": str(tmp_path / "other" / "model.gguf"),
    }).status_code == 409
    assert client.post("/api/desktop/setup/complete-local", json=payload).status_code == 400
    assert events == []
    route[0] = "http://127.0.0.1:8000/v1/chat/completions"
    assert client.post("/api/desktop/setup/complete-local", json=payload).status_code == 200
    assert events[0] == ("settings", {"default_endpoint_id": "local", "default_model": model_path})
    assert events[1][1].auto_start is True
    assert client.app.state.desktop_pending_setup is None


def test_local_completion_stops_owned_process_if_saving_fails(client, monkeypatch, tmp_path):
    import src.endpoint_resolver
    import src.settings

    path = str(tmp_path / "model.gguf")
    client.app.state.desktop_pending_setup = (DesktopSetup(source="local_file", model=path, model_path=path), True)
    client.app.state.launcher_model_status = lambda: {
        "status": "ready", "base_url": "http://127.0.0.1:8000/v1", "verified_model_ids": [path],
    }
    stopped = []
    client.app.state.desktop_stop_model = lambda: stopped.append(True)
    monkeypatch.setattr(src.endpoint_resolver, "resolve_endpoint_by_id",
                        lambda *args, **kwargs: ("http://127.0.0.1:8000/v1/chat/completions", path, {}))
    monkeypatch.setattr(src.settings, "load_settings", lambda: {})
    def fail(value):
        raise OSError("disk full")
    monkeypatch.setattr(src.settings, "save_settings", fail)
    response = client.post("/api/desktop/setup/complete-local", json={"endpoint_id": "local", "model": path})
    assert response.status_code == 500
    assert "disk full" in response.json()["detail"]
    assert stopped == [True]
    assert client.app.state.desktop_pending_setup is None


def test_selection_restores_previous_default_if_setup_save_fails(monkeypatch):
    import src.settings

    previous = {"default_endpoint_id": "old", "default_model": "old-model", "other": True}
    writes = []
    monkeypatch.setattr(src.settings, "load_settings", lambda: previous)
    monkeypatch.setattr(src.settings, "save_settings", lambda value: writes.append(value))
    def fail(value):
        raise OSError("disk full")
    monkeypatch.setattr(setup_routes, "save_desktop_setup", fail)
    with pytest.raises(OSError, match="disk full"):
        setup_routes._persist_selection(
            DesktopSetup(source="local_server", endpoint_id="new", model="new-model"), "new",
        )
    assert writes == [
        {"default_endpoint_id": "new", "default_model": "new-model", "other": True},
        previous,
    ]


def test_external_selection_validates_and_tests_before_saving(client, monkeypatch):
    import src.endpoint_resolver
    import src.llm_core
    import src.settings

    events = []
    monkeypatch.setattr(src.endpoint_resolver, "resolve_endpoint_by_id",
                        lambda *args, **kwargs: ("http://127.0.0.1:8000/v1/chat/completions", "m", {}))
    monkeypatch.setattr(src.llm_core, "llm_call", lambda *args, **kwargs: events.append("prompt") or "OK")
    monkeypatch.setattr(src.settings, "load_settings", lambda: {})
    monkeypatch.setattr(src.settings, "save_settings", lambda value: events.append(("settings", value)))
    monkeypatch.setattr(setup_routes, "save_desktop_setup", lambda value: events.append(("setup", value)))
    payload = {"source": "local_server", "endpoint_id": "endpoint", "model": "m"}

    assert client.post("/api/desktop/setup/external-model", json={**payload, "model": "Qwen"}).status_code == 400
    assert events == []
    response = client.post("/api/desktop/setup/external-model", json=payload)
    assert response.status_code == 200
    assert events == [
        "prompt",
        ("settings", {"default_endpoint_id": "endpoint", "default_model": "m"}),
        ("setup", DesktopSetup(source="local_server", endpoint_id="endpoint", model="m")),
    ]


@pytest.mark.parametrize("owned", [True, False])
def test_external_selection_stops_only_owned_old_server(client, monkeypatch, owned):
    import src.endpoint_resolver
    import src.llm_core
    import src.settings

    client.app.state.launcher_model_status = lambda: {
        "started_by_launcher": owned, "base_url": "http://127.0.0.1:8000/v1",
    }
    stopped = []
    client.app.state.desktop_stop_model = lambda: stopped.append(True)
    monkeypatch.setattr(src.endpoint_resolver, "resolve_endpoint_by_id",
                        lambda *args, **kwargs: ("http://127.0.0.1:9000/v1/chat/completions", "m", {}))
    monkeypatch.setattr(src.llm_core, "llm_call", lambda *args, **kwargs: "OK")
    monkeypatch.setattr(src.settings, "load_settings", lambda: {})
    monkeypatch.setattr(src.settings, "save_settings", lambda value: None)
    monkeypatch.setattr(setup_routes, "save_desktop_setup", lambda value: None)
    response = client.post("/api/desktop/setup/external-model", json={
        "source": "local_server", "endpoint_id": "endpoint", "model": "m",
    })
    assert response.status_code == 200
    assert stopped == ([True] if owned else [])


def test_external_selection_rejects_relabeling_owned_server(client, monkeypatch):
    import src.endpoint_resolver

    client.app.state.launcher_model_status = lambda: {
        "started_by_launcher": True, "base_url": "http://127.0.0.1:8000/v1",
    }
    monkeypatch.setattr(src.endpoint_resolver, "resolve_endpoint_by_id",
                        lambda *args, **kwargs: ("http://localhost:8000/v1/chat/completions", "m", {}))
    response = client.post("/api/desktop/setup/external-model", json={
        "source": "local_server", "endpoint_id": "endpoint", "model": "m",
    })
    assert response.status_code == 409


@pytest.mark.parametrize("failure", ["missing", "empty", "error"])
def test_external_selection_never_saves_if_prompt_fails(client, monkeypatch, failure):
    import src.endpoint_resolver
    import src.llm_core

    route = None if failure == "missing" else ("https://provider.example/v1/chat/completions", "m", {})
    monkeypatch.setattr(src.endpoint_resolver, "resolve_endpoint_by_id", lambda *args, **kwargs: route)
    def prompt(*args, **kwargs):
        if failure == "error":
            raise HTTPException(502, "upstream failed")
        return ""
    monkeypatch.setattr(src.llm_core, "llm_call", prompt)
    saved = []
    monkeypatch.setattr(setup_routes, "save_desktop_setup", saved.append)
    response = client.post("/api/desktop/setup/external-model", json={
        "source": "cloud", "endpoint_id": "endpoint", "model": "m",
    })
    assert response.status_code in (400, 502)
    assert saved == []


def test_cloud_selection_refuses_unencrypted_transport(client, monkeypatch):
    import src.endpoint_resolver
    monkeypatch.setattr(src.endpoint_resolver, "resolve_endpoint_by_id",
                        lambda *args, **kwargs: ("http://provider.example/v1/chat/completions", "m", {}))
    response = client.post("/api/desktop/setup/external-model", json={
        "source": "cloud", "endpoint_id": "endpoint", "model": "m",
    })
    assert response.status_code == 400
    assert "HTTPS" in response.json()["detail"]
