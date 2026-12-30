"""Find GGUF models already on this computer for desktop first-run setup."""

from __future__ import annotations

import os
from pathlib import Path

from src.desktop_setup import is_prohibited_desktop_model

_SKIP_DIR_NAMES = {".cache", ".locks", "blobs"}
_MAX_SCAN_FILES = 400


def huggingface_hub_dirs() -> list[Path]:
    candidates: list[Path] = []

    def add(value: str | os.PathLike[str] | None) -> None:
        if not value:
            return
        path = Path(os.path.expandvars(os.path.expanduser(str(value))))
        if path not in candidates:
            candidates.append(path)

    add(os.environ.get("HUGGINGFACE_HUB_CACHE"))
    hf_home = os.environ.get("HF_HOME")
    if hf_home:
        add(Path(hf_home) / "hub")
    add(Path.home() / ".cache" / "huggingface" / "hub")
    return candidates


def _is_model_gguf(path: Path) -> bool:
    name = path.name
    lowered = name.lower()
    if not lowered.endswith(".gguf") or name.startswith("._"):
        return False
    if "mmproj" in lowered:
        return False
    if is_prohibited_desktop_model(name) or is_prohibited_desktop_model(str(path)):
        return False
    return True


def _safe_resolve(path: Path) -> Path | None:
    try:
        resolved = path.resolve()
    except OSError:
        return None
    if not resolved.is_file() or not _is_model_gguf(resolved):
        return None
    return resolved


def _repo_id_from_hf_dir(name: str) -> str:
    if not name.startswith("models--"):
        return ""
    return name[len("models--"):].replace("--", "/")


def _iter_ggufs(root: Path):
    if not root.is_dir():
        return
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [
            name for name in dirnames
            if name not in _SKIP_DIR_NAMES and not name.startswith(".")
        ]
        for filename in filenames:
            scanned += 1
            if scanned > _MAX_SCAN_FILES:
                return
            candidate = Path(dirpath) / filename
            resolved = _safe_resolve(candidate)
            if resolved is not None:
                yield resolved


def _entry(path: Path, *, repo_id: str = "", source: str) -> dict:
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return {
        "path": str(path),
        "name": path.name,
        "size": size,
        "repo_id": repo_id,
        "source": source,
    }


def list_local_desktop_models(models_dir: str | os.PathLike[str] | None = None) -> list[dict]:
    """Return unique local GGUF files from the setup folder and Hugging Face cache."""
    found: dict[str, dict] = {}

    def remember(path: Path, *, repo_id: str = "", source: str) -> None:
        key = os.path.normcase(str(path))
        if key not in found:
            found[key] = _entry(path, repo_id=repo_id, source=source)

    if models_dir is not None:
        for path in _iter_ggufs(Path(models_dir)):
            repo_id = ""
            try:
                relative = path.relative_to(Path(models_dir).resolve())
                if relative.parts:
                    repo_id = relative.parts[0].replace("--", "/")
            except (OSError, ValueError):
                repo_id = ""
            remember(path, repo_id=repo_id, source="setup")

    for hub in huggingface_hub_dirs():
        if not hub.is_dir():
            continue
        try:
            children = sorted(hub.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or not child.name.startswith("models--"):
                continue
            repo_id = _repo_id_from_hf_dir(child.name)
            snapshots = child / "snapshots"
            scan_root = snapshots if snapshots.is_dir() else child
            for path in _iter_ggufs(scan_root):
                remember(path, repo_id=repo_id, source="huggingface")

    models = list(found.values())
    models.sort(key=lambda item: (item["name"].lower(), item["path"].lower()))
    return models


def find_local_desktop_model(
    *,
    repo_id: str = "",
    filename: str = "",
    models_dir: str | os.PathLike[str] | None = None,
) -> dict | None:
    repo_id = (repo_id or "").strip()
    filename = Path(filename or "").name
    matches = []
    for item in list_local_desktop_models(models_dir):
        if filename and item["name"] != filename:
            continue
        if repo_id and item.get("repo_id") != repo_id:
            continue
        matches.append(item)
    if not matches:
        return None
    setup_matches = [item for item in matches if item["source"] == "setup"]
    return (setup_matches or matches)[0]
