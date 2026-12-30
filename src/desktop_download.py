"""Explicit public-model downloads for desktop first-run setup."""

import hashlib
import re
import shutil
from pathlib import Path, PurePosixPath

import httpx2
from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub.utils import HFValidationError, validate_repo_id
from src.desktop_local_models import find_local_desktop_model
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


def _verify_model_file(path: Path, selected: dict) -> Path:
    if not path.is_file():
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


def download_public_model(repo_id: str, revision: str, filename: str, models_dir: Path) -> Path:
    info = inspect_public_model(repo_id)
    if not revision or revision != info["revision"]:
        raise ModelDownloadError("The repository changed. Inspect it again before downloading.")
    selected = next((entry for entry in info["files"] if entry["name"] == filename), None)
    if not selected:
        raise ModelDownloadError("Select an available, supported model file.")
    existing = find_local_desktop_model(repo_id=repo_id, filename=filename, models_dir=models_dir)
    if existing:
        try:
            return _verify_model_file(Path(existing["path"]), selected)
        except ModelDownloadError:
            pass
    root = Path(models_dir)
    root.mkdir(parents=True, exist_ok=True)
    destination = root / repo_id.replace("/", "--")
    destination.mkdir(exist_ok=True)
    if not destination.resolve().is_relative_to(root.resolve()):
        raise ModelDownloadError("The model download directory points outside the models folder.")
    destination_file = destination / filename
    if destination_file.is_file():
        try:
            return _verify_model_file(destination_file, selected)
        except ModelDownloadError:
            pass
    if shutil.disk_usage(destination).free < selected["size"]:
        raise ModelDownloadError("There is not enough free disk space for the selected model.")
    try:
        path = Path(hf_hub_download(
            repo_id=repo_id, filename=filename, revision=revision,
            local_dir=destination, token=False,
        ))
    except (httpx2.HTTPError, OSError, RuntimeError, ValueError) as exc:
        raise ModelDownloadError(f"Could not download the selected model: {exc}") from exc
    if not path.resolve().is_relative_to(destination.resolve()):
        raise ModelDownloadError("The downloaded model is not in the expected directory.")
    return _verify_model_file(path, selected)
