"""Persist an explicitly selected desktop model without storing credentials."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from core.atomic_io import atomic_write_json
from src.constants import DATA_DIR


class DesktopSetupError(ValueError):
    """The desktop setup record is invalid or cannot be read."""


def is_prohibited_desktop_model(model: str) -> bool:
    name = model.casefold()
    return "qwen" in name or bool(re.search(r"(?<![a-z0-9])(?:qwq|qvq)(?![a-z])", name))


def is_desktop_model_allowed(model: str) -> bool:
    return os.getenv("ODYSSEUS_DESKTOP_LOCAL") != "1" or not is_prohibited_desktop_model(model)


def is_desktop_model_entry_allowed(model: str, sources: dict) -> bool:
    return is_desktop_model_allowed(model) and all(
        is_desktop_model_allowed(value)
        for value in sources.values() if isinstance(value, str)
    )


def desktop_explicit_model_selected(env_name: str, model: str) -> bool:
    if os.getenv("ODYSSEUS_DESKTOP_LOCAL") != "1":
        return True
    selected = os.getenv(env_name, "").strip()
    return bool(selected and selected == model and is_desktop_model_allowed(selected))


def same_model_path(left: str | os.PathLike, right: str | os.PathLike) -> bool:
    left, right = os.fspath(left), os.fspath(right)
    if not os.path.isabs(left) or not os.path.isabs(right):
        return False
    return os.path.normcase(os.path.realpath(left)) == os.path.normcase(os.path.realpath(right))


@dataclass(frozen=True)
class DesktopSetup:
    source: Literal["local_file", "local_server", "cloud"]
    model: str
    endpoint_id: str = ""
    model_path: str = ""
    auto_start: bool = False
    version: int = 1


def _validate_setup(value: object) -> DesktopSetup:
    if not isinstance(value, dict):
        raise DesktopSetupError("Desktop setup must be an object.")
    keys = {"version", "source", "model", "endpoint_id", "model_path", "auto_start"}
    if set(value) != keys:
        raise DesktopSetupError("Desktop setup has missing or unrecognized fields.")
    if type(value["version"]) is not int or value["version"] != 1:
        raise DesktopSetupError("Unsupported desktop setup version.")
    source = value["source"]
    if source not in ("local_file", "local_server", "cloud"):
        raise DesktopSetupError("Select a supported model source.")
    for key in ("model", "endpoint_id", "model_path"):
        if not isinstance(value[key], str) or value[key] != value[key].strip():
            raise DesktopSetupError(f"Desktop setup {key} must be a trimmed string.")
    if not value["model"]:
        raise DesktopSetupError("Select a model before completing setup.")
    if is_prohibited_desktop_model(value["model"]) or is_prohibited_desktop_model(value["model_path"]):
        raise DesktopSetupError("This model is not supported by desktop setup.")
    if type(value["auto_start"]) is not bool:
        raise DesktopSetupError("Desktop setup auto_start must be a boolean.")
    if source == "local_file":
        model_path = Path(value["model_path"])
        if not model_path.is_absolute() or model_path.suffix.lower() != ".gguf":
            raise DesktopSetupError("Select an absolute GGUF model path.")
        if value["endpoint_id"]:
            raise DesktopSetupError("A local model file cannot use an endpoint ID.")
    else:
        if not value["endpoint_id"] or value["model_path"] or value["auto_start"]:
            raise DesktopSetupError(
                "External models require an endpoint ID and cannot be auto-started."
            )
    return DesktopSetup(**value)


def load_desktop_setup(data_dir: str | os.PathLike[str] = DATA_DIR) -> DesktopSetup | None:
    path = Path(data_dir) / "desktop-setup.json"
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DesktopSetupError(f"Cannot read desktop setup at {path}: {exc}") from exc
    return _validate_setup(data)


def save_desktop_setup(setup: DesktopSetup, data_dir: str | os.PathLike[str] = DATA_DIR) -> None:
    validated = validate_desktop_setup(setup)
    atomic_write_json(str(Path(data_dir) / "desktop-setup.json"), asdict(validated), indent=2)


def validate_desktop_setup(setup: DesktopSetup) -> DesktopSetup:
    return _validate_setup(asdict(setup))
