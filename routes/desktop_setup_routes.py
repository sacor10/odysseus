"""First-run controls for an account-free local desktop instance."""

import asyncio
import os
import threading
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StrictBool

from core.middleware import require_admin
from src.auth_helpers import is_direct_loopback_request
from src.constants import DATA_DIR
from src.desktop_setup import (
    DesktopSetup, DesktopSetupError, load_desktop_setup, save_desktop_setup,
    validate_desktop_setup,
)
from src.windows_runtime import (
    RuntimeInstallError,
    detect_windows_hardware,
    install_cpu_runtime,
    install_vulkan_runtime,
    installed_cpu_runtime,
    installed_vulkan_runtime,
)

router = APIRouter()
_runtime_lock = threading.Lock()


def _require_desktop(request: Request) -> None:
    if os.getenv("ODYSSEUS_DESKTOP_LOCAL") != "1" or not is_direct_loopback_request(request):
        raise HTTPException(403, "Local desktop setup is unavailable.")
    require_admin(request)


def _persist_selection(setup: DesktopSetup, endpoint_id: str) -> None:
    from src.settings import load_settings, save_settings
    previous = dict(load_settings())
    settings = dict(previous)
    settings["default_endpoint_id"] = endpoint_id
    settings["default_model"] = setup.model
    save_settings(settings)
    try:
        save_desktop_setup(setup)
    except OSError as exc:
        try:
            save_settings(previous)
        except OSError as rollback_error:
            raise OSError(f"{exc}; restoring the previous model settings also failed: {rollback_error}") from exc
        raise


@router.get("/api/desktop/setup")
def desktop_setup_status(request: Request):
    _require_desktop(request)
    runtime_root = Path(DATA_DIR).parent / "runtime"
    models_dir = Path(DATA_DIR).parent / "models"
    try:
        setup = load_desktop_setup()
        vulkan_runtime = installed_vulkan_runtime(runtime_root)
        cpu_runtime = installed_cpu_runtime(runtime_root)
    except (DesktopSetupError, RuntimeInstallError) as exc:
        raise HTTPException(500, str(exc)) from exc
    installed_runtimes = [
        name for name, path in (("vulkan", vulkan_runtime), ("cpu", cpu_runtime))
        if path is not None
    ]
    hardware = detect_windows_hardware(models_dir)
    return {
        "configured": setup is not None,
        "source": setup.source if setup else None,
        "auto_start": setup.auto_start if setup and setup.source == "local_file" else None,
        "runtime_installed": bool(installed_runtimes),
        "installed_runtimes": installed_runtimes,
        "recommended_runtime": "vulkan" if hardware.get("vulkan_recommended") else "cpu",
        "models_dir": str(models_dir),
        "hardware": hardware,
    }


class RuntimeInstallRequest(BaseModel):
    consent: StrictBool
    variant: Literal["cpu", "vulkan"] = "cpu"


@router.post("/api/desktop/setup/runtime")
async def desktop_install_runtime(payload: RuntimeInstallRequest, request: Request):
    _require_desktop(request)
    if not payload.consent:
        raise HTTPException(400, "Runtime download requires your approval.")

    def install():
        with _runtime_lock:
            runtime_root = Path(DATA_DIR).parent / "runtime"
            if payload.variant == "vulkan":
                return install_vulkan_runtime(runtime_root)
            return install_cpu_runtime(runtime_root)

    try:
        path = await asyncio.to_thread(install)
    except RuntimeInstallError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {"installed": True, "variant": payload.variant, "path": str(path)}


class LocalModelRequest(BaseModel):
    model_path: str
    auto_start: StrictBool


class AutoStartRequest(BaseModel):
    auto_start: StrictBool


@router.post("/api/desktop/setup/auto-start")
def desktop_update_auto_start(payload: AutoStartRequest, request: Request):
    _require_desktop(request)
    try:
        setup = load_desktop_setup()
        if not setup or setup.source != "local_file":
            raise HTTPException(409, "No local model file is configured.")
        save_desktop_setup(replace(setup, auto_start=payload.auto_start))
    except DesktopSetupError as exc:
        raise HTTPException(500, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, f"Could not save auto-start preference: {exc}") from exc
    return {"auto_start": payload.auto_start}


@router.get("/api/desktop/setup/model-info")
async def desktop_model_info(request: Request, repo_id: str):
    _require_desktop(request)
    from src.desktop_download import ModelDownloadError, inspect_public_model
    try:
        return await asyncio.to_thread(inspect_public_model, repo_id)
    except ModelDownloadError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/api/desktop/setup/cookbook")
async def desktop_cookbook_models(
    request: Request,
    search: str = "",
    sort: Literal["trending", "downloads", "likes"] = "trending",
    limit: int = 30,
):
    _require_desktop(request)
    from src.desktop_download import ModelDownloadError, search_public_gguf_models
    hardware = detect_windows_hardware(Path(DATA_DIR).parent / "models")
    clamped = max(1, min(limit, 50))
    try:
        return await asyncio.to_thread(
            search_public_gguf_models,
            search=search,
            sort=sort,
            limit=clamped,
            hardware=hardware,
        )
    except ModelDownloadError as exc:
        raise HTTPException(503, str(exc)) from exc


class ModelDownloadRequest(BaseModel):
    repo_id: str
    revision: str
    filename: str
    consent: StrictBool


@router.post("/api/desktop/setup/download")
async def desktop_download_model(payload: ModelDownloadRequest, request: Request):
    _require_desktop(request)
    if not payload.consent:
        raise HTTPException(400, "Model download requires your approval.")
    from src.desktop_download import ModelDownloadError, download_public_model
    try:
        path = await asyncio.to_thread(
            download_public_model, payload.repo_id, payload.revision, payload.filename,
            Path(DATA_DIR).parent / "models",
        )
    except ModelDownloadError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {"path": str(path)}


@router.post("/api/desktop/setup/browse")
async def desktop_browse_model(request: Request):
    _require_desktop(request)
    browse = getattr(request.app.state, "desktop_browse_model", None)
    if not browse:
        raise HTTPException(503, "The desktop file picker is unavailable.")
    return {"path": await asyncio.to_thread(browse)}


@router.post("/api/desktop/setup/local-model")
async def desktop_select_local_model(payload: LocalModelRequest, request: Request):
    _require_desktop(request)
    start = getattr(request.app.state, "desktop_start_model", None)
    if not start:
        raise HTTPException(503, "The desktop model launcher is unavailable.")
    try:
        return await asyncio.to_thread(start, payload.model_path, payload.auto_start)
    except DesktopSetupError as exc:
        raise HTTPException(503, str(exc)) from exc


class ExternalModelRequest(BaseModel):
    source: Literal["local_server", "cloud"]
    endpoint_id: str
    model: str


class CompleteLocalModelRequest(BaseModel):
    endpoint_id: str
    model: str


@router.post("/api/desktop/setup/complete-local")
async def desktop_complete_local_model(payload: CompleteLocalModelRequest, request: Request):
    _require_desktop(request)
    pending = getattr(request.app.state, "desktop_pending_setup", None)
    status = getattr(request.app.state, "launcher_model_status", None)
    if not pending or not status:
        raise HTTPException(409, "Start and verify the selected model first.")
    setup, started = pending
    model_status = await asyncio.to_thread(status)
    if model_status["status"] != "ready" or payload.model not in model_status.get("verified_model_ids", []):
        raise HTTPException(409, "The selected model is no longer ready.")

    from src.endpoint_resolver import build_chat_url, resolve_endpoint_by_id
    route = await asyncio.to_thread(
        resolve_endpoint_by_id, payload.endpoint_id, payload.model, require_exact_model=True
    )
    if not route:
        raise HTTPException(400, "The selected model endpoint is unavailable.")
    target, expected = urlparse(route[0]), urlparse(model_status["base_url"])
    if (target.hostname not in {"localhost", "127.0.0.1", "::1"}
            or expected.hostname not in {"localhost", "127.0.0.1", "::1"}
            or target.scheme != expected.scheme or target.port != expected.port
            or target.path != urlparse(build_chat_url(model_status["base_url"])).path):
        raise HTTPException(400, "The model endpoint does not match the started local server.")

    try:
        setup = validate_desktop_setup(DesktopSetup(
            source="local_file", model=payload.model, model_path=setup.model_path,
            auto_start=setup.auto_start,
        ))
    except DesktopSetupError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        _persist_selection(setup, payload.endpoint_id)
    except OSError as exc:
        if started:
            await asyncio.to_thread(request.app.state.desktop_stop_model)
        request.app.state.desktop_pending_setup = None
        raise HTTPException(500, f"Could not save the selected model: {exc}") from exc
    request.app.state.desktop_pending_setup = None
    return {"model": setup.model, "endpoint_id": payload.endpoint_id}


@router.post("/api/desktop/setup/external-model")
async def desktop_select_external_model(payload: ExternalModelRequest, request: Request):
    _require_desktop(request)
    try:
        setup = validate_desktop_setup(DesktopSetup(
            source=payload.source, endpoint_id=payload.endpoint_id, model=payload.model
        ))
    except DesktopSetupError as exc:
        raise HTTPException(400, str(exc)) from exc

    from src.endpoint_resolver import resolve_endpoint_by_id
    route = await asyncio.to_thread(
        resolve_endpoint_by_id, setup.endpoint_id, setup.model, require_exact_model=True
    )
    if not route:
        raise HTTPException(400, "The selected endpoint or model is unavailable.")
    url, model, headers = route
    if setup.source == "cloud" and urlparse(url).scheme.lower() != "https":
        raise HTTPException(400, "Cloud provider URLs must use HTTPS.")
    status = getattr(request.app.state, "launcher_model_status", None)
    if status:
        current = await asyncio.to_thread(status)
        current_url, selected_url = urlparse(current["base_url"]), urlparse(url)
        loopback = {"localhost", "127.0.0.1", "::1"}
        same_host = current_url.hostname == selected_url.hostname or (
            current_url.hostname in loopback and selected_url.hostname in loopback
        )
        if (current.get("started_by_launcher") and same_host
                and current_url.port == selected_url.port and current_url.scheme == selected_url.scheme):
            raise HTTPException(409, "This server is owned by Odysseus. Select its local model file instead.")
    from src.llm_core import llm_call
    answer = await asyncio.to_thread(
        llm_call, url, model,
        [{"role": "user", "content": f"Reply OK. Verification: {uuid.uuid4().hex}"}],
        headers=headers, temperature=0, max_tokens=16, timeout=60,
    )
    if not isinstance(answer, str) or not answer.strip():
        raise HTTPException(502, "The selected model returned an empty response.")

    try:
        _persist_selection(setup, setup.endpoint_id)
    except OSError as exc:
        raise HTTPException(500, f"Could not save the selected model: {exc}") from exc
    if status and (await asyncio.to_thread(status)).get("started_by_launcher"):
        await asyncio.to_thread(request.app.state.desktop_stop_model)
        request.app.state.launcher_model_status = None
        request.app.state.desktop_pending_setup = None
    return {"model": setup.model, "endpoint_id": setup.endpoint_id}
