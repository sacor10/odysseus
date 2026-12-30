"""Explicit public-model downloads for desktop first-run setup."""

import hashlib
import re
import shutil
from pathlib import Path, PurePosixPath

import httpx
import httpx2
from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub.utils import HFValidationError, validate_repo_id
from src.desktop_setup import is_prohibited_desktop_model


class ModelDownloadError(ValueError):
    """A model could not be inspected or downloaded."""


def _validate_repo(repo_id: str) -> str:
    if not isinstance(repo_id, str) or repo_id != repo_id.strip() or is_prohibited_desktop_model(repo_id):
        raise ModelDownloadError("Enter a supported public model repository.")
    try:
        validate_repo_id(repo_id)
    except HFValidationError as exc:
        raise ModelDownloadError(f"Invalid model repository: {exc}") from exc
    if "/" not in repo_id:
        raise ModelDownloadError("Enter the repository as owner/name.")
    return repo_id


def _safe_model_file(name: str) -> bool:
    path = PurePosixPath(name)
    return bool(
        name and "\\" not in name and ":" not in name and "\x00" not in name
        and not path.is_absolute() and all(part not in {".", ".."} for part in path.parts)
        and name.lower().endswith(".gguf") and not is_prohibited_desktop_model(name)
        and not re.search(r"-\d{5}-of-\d{5}\.gguf$", name, re.IGNORECASE)
    )


def inspect_public_model(repo_id: str) -> dict:
    repo_id = _validate_repo(repo_id)
    try:
        info = HfApi().model_info(repo_id, files_metadata=True, token=False)
    except (httpx2.HTTPError, OSError, ValueError) as exc:
        raise ModelDownloadError(f"Could not inspect the public model repository: {exc}") from exc
    files = []
    for file in info.siblings or []:
        digest = getattr(getattr(file, "lfs", None), "sha256", None)
        if (_safe_model_file(file.rfilename) and isinstance(file.size, int) and file.size > 0
                and isinstance(digest, str) and re.fullmatch(r"[a-fA-F0-9]{64}", digest)):
            files.append({"name": file.rfilename, "size": file.size, "sha256": digest.lower()})
    license_name = getattr(info.card_data, "license", None) if info.card_data else None
    return {"repository": repo_id, "revision": info.sha, "license": license_name or "not specified", "files": files}


def download_public_model(repo_id: str, revision: str, filename: str, models_dir: Path) -> Path:
    info = inspect_public_model(repo_id)
    if not revision or revision != info["revision"]:
        raise ModelDownloadError("The repository changed. Inspect it again before downloading.")
    selected = next((entry for entry in info["files"] if entry["name"] == filename), None)
    if not selected:
        raise ModelDownloadError("Select an available, supported model file.")
    root = Path(models_dir)
    root.mkdir(parents=True, exist_ok=True)
    destination = root / repo_id.replace("/", "--")
    destination.mkdir(exist_ok=True)
    if not destination.resolve().is_relative_to(root.resolve()):
        raise ModelDownloadError("The model download directory points outside the models folder.")
    if shutil.disk_usage(destination).free < selected["size"]:
        raise ModelDownloadError("There is not enough free disk space for the selected model.")
    try:
        path = Path(hf_hub_download(
            repo_id=repo_id, filename=filename, revision=revision,
            local_dir=destination, token=False,
        ))
    except (httpx2.HTTPError, OSError, RuntimeError, ValueError) as exc:
        raise ModelDownloadError(f"Could not download the selected model: {exc}") from exc
    if not path.resolve().is_relative_to(destination.resolve()) or not path.is_file():
        raise ModelDownloadError("The downloaded model is not in the expected directory.")
    if path.stat().st_size != selected["size"]:
        raise ModelDownloadError("The downloaded model size does not match the repository metadata.")
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise ModelDownloadError(f"Could not verify the downloaded model: {exc}") from exc
    if digest.hexdigest() != selected["sha256"]:
        raise ModelDownloadError("The downloaded model hash does not match the repository metadata.")
    return path.resolve()


_COOKBOOK_ALLOWED_PIPELINES = {None, "", "text-generation", "image-text-to-text", "conversational"}
_COOKBOOK_EXCLUDED_SUBSTRINGS = (
    "lora", "adapter", "peft", "qlora", "embed", "rerank",
    "whisper", "tts", "kokoro", "bark", "orpheus", "speech", "audio", "music",
)
_COOKBOOK_SORT_MAP = {
    "trending": "trendingScore",
    "downloads": "downloads",
    "likes": "likes",
}


def _parse_params_b(repo_id: str) -> float | None:
    name = (repo_id or "").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[-_][aA]\d+(?:\.\d+)?[bB](?![a-zA-Z0-9])", "", name)
    match = re.search(r"(?<![a-zA-Z0-9])(\d+(?:\.\d+)?)\s*[bB](?![a-zA-Z0-9])", cleaned)
    if not match:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    return value if value > 0 else None


def _estimate_fit(est_q4_gb: float | None, hardware: dict | None) -> str:
    if est_q4_gb is None or not isinstance(hardware, dict):
        return "unknown"
    vram = hardware.get("gpu_vram_gb")
    ram = hardware.get("ram_gb")
    if isinstance(vram, (int, float)) and est_q4_gb * 1.25 + 2.0 <= vram:
        return "gpu"
    if isinstance(ram, (int, float)) and est_q4_gb * 1.25 <= ram:
        return "ram"
    if isinstance(vram, (int, float)) or isinstance(ram, (int, float)):
        return "tight"
    return "unknown"


def search_public_gguf_models(
    search: str = "",
    sort: str = "trending",
    limit: int = 30,
    hardware: dict | None = None,
) -> dict:
    api_sort = _COOKBOOK_SORT_MAP.get((sort or "").strip().lower(), "trendingScore")
    clamped = max(1, min(int(limit or 30), 50))
    params = {
        "filter": "gguf",
        "sort": api_sort,
        "direction": "-1",
        "limit": str(min(max(clamped * 3, 45), 100)),
    }
    query = (search or "").strip()
    if query:
        params["search"] = query

    try:
        response = httpx.get("https://huggingface.co/api/models", params=params, timeout=15)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise ModelDownloadError(f"Could not search public Hugging Face GGUF models: {exc}") from exc

    if not isinstance(payload, list):
        raise ModelDownloadError("Unexpected response from Hugging Face model catalog.")

    models = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        if item.get("gated") or item.get("private"):
            continue
        repo_id = item.get("id")
        if not isinstance(repo_id, str) or "/" not in repo_id or is_prohibited_desktop_model(repo_id):
            continue
        pipeline_tag = item.get("pipeline_tag")
        if pipeline_tag not in _COOKBOOK_ALLOWED_PIPELINES:
            continue
        lowered = repo_id.casefold()
        if any(token in lowered for token in _COOKBOOK_EXCLUDED_SUBSTRINGS):
            continue
        params_b = _parse_params_b(repo_id)
        est_q4_gb = round(params_b * 0.58, 1) if params_b is not None else None
        models.append({
            "repository": repo_id,
            "params_b": params_b,
            "est_q4_gb": est_q4_gb,
            "fit": _estimate_fit(est_q4_gb, hardware),
            "downloads": int(item.get("downloads") or 0),
            "likes": int(item.get("likes") or 0),
            "pipeline_tag": pipeline_tag or "",
        })
        if len(models) >= clamped:
            break

    return {"models": models, "hardware": hardware or {}}
