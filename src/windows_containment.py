"""Trusted launcher bridge for Windows AppContainer containment."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.runtime_paths import get_app_root

logger = logging.getLogger(__name__)

HELPER_NAME = "OdysseusContainment.exe"
_PROBE_TIMEOUT_S = 15
_PROBE_CACHE_TTL_S = 20.0
_PROBE_CACHE: dict[tuple[str, str], tuple[float, HelperProbe]] = {}


@dataclass(frozen=True)
class HelperProbe:
    available: bool
    reason: str
    mechanism: str = "windows_appcontainer"
    details: Mapping[str, Any] | None = None

    @property
    def refuses(self) -> bool:
        return not self.available


def helper_path() -> str | None:
    candidates = [
        Path(get_app_root()) / HELPER_NAME,
    ]
    if getattr(sys, "frozen", False):
        candidates.extend([
            Path(sys.executable).resolve().parent / HELPER_NAME,
        ])
    else:
        candidates.extend([
            Path(get_app_root()) / "desktop-maui" / "containment" / HELPER_NAME,
            Path(get_app_root()) / "desktop-maui" / "dist" / HELPER_NAME,
        ])
    seen: set[str] = set()
    for candidate in candidates:
        normalized = os.path.normcase(os.path.abspath(str(candidate)))
        if normalized in seen:
            continue
        seen.add(normalized)
        if candidate.is_file():
            return str(candidate.resolve())
    return None


def clear_probe_cache() -> None:
    _PROBE_CACHE.clear()


def _parse_probe_output(completed: subprocess.CompletedProcess[str]) -> HelperProbe:
    raw = (completed.stdout or "").strip()
    try:
        data = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        logger.warning(
            "Windows containment probe returned invalid JSON: %s",
            raw[:300],
        )
        return HelperProbe(False, "containment helper returned invalid probe output")
    if not isinstance(data, dict):
        return HelperProbe(False, "containment helper returned invalid probe output")
    if completed.returncode == 0 and data.get("ok") is True and data.get("dead") is True:
        return HelperProbe(True, "", details=data)
    reason = str(data.get("error") or completed.stderr or "containment helper probe failed").strip()
    logger.warning("Windows containment probe failed: %s", reason[:500])
    return HelperProbe(False, reason[:500], details=data)


def probe(workspace: str) -> HelperProbe:
    if not sys.platform.startswith("win"):
        return HelperProbe(False, "Windows containment is not available on this platform")
    executable = helper_path()
    if not executable:
        return HelperProbe(
            False,
            f"the packaged {HELPER_NAME} helper is missing",
        )
    workspace_key = os.path.normcase(os.path.abspath(workspace))
    cache_key = (workspace_key, os.path.normcase(executable))
    cached = _PROBE_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < _PROBE_CACHE_TTL_S:
        return cached[1]
    try:
        completed = subprocess.run(
            [executable, "probe", "--workspace", os.path.abspath(workspace)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_PROBE_TIMEOUT_S,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
    except subprocess.TimeoutExpired:
        logger.warning("Windows containment functional probe timed out")
        result = HelperProbe(False, "containment helper probe timed out")
        _PROBE_CACHE[cache_key] = (time.monotonic(), result)
        return result
    except OSError as exc:
        logger.warning("Windows containment helper could not be started: %s", exc)
        result = HelperProbe(False, f"containment helper could not be started: {exc}")
        _PROBE_CACHE[cache_key] = (time.monotonic(), result)
        return result
    result = _parse_probe_output(completed)
    _PROBE_CACHE[cache_key] = (time.monotonic(), result)
    return result


def launch_config(
    *,
    workspace: str,
    argv: Sequence[str],
    env: Mapping[str, str],
    ready_token: str,
    job_name: str,
    wall_clock_s: int,
    readonly_extra: Sequence[str] = (),
    writable_extra: Sequence[str] = (),
) -> bytes:
    payload = {
        "workspace": os.path.abspath(workspace),
        "argv": [str(value) for value in argv],
        "env": {str(key): str(value) for key, value in env.items()},
        "ready_token": str(ready_token),
        "job_name": str(job_name),
        "wall_clock_s": int(wall_clock_s),
        "readonly_extra": [os.path.abspath(value) for value in readonly_extra],
        "writable_extra": [os.path.abspath(value) for value in writable_extra],
    }
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("utf-8") + b"\n"


def terminate_job(job_name: str, *, timeout_s: float = 8.0) -> dict[str, Any]:
    executable = helper_path()
    if not executable:
        return {"ok": False, "dead": False, "error": f"missing {HELPER_NAME}"}
    try:
        completed = subprocess.run(
            [executable, "terminate", "--job-name", str(job_name or "")],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1.0, float(timeout_s)),
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Windows containment job termination failed: %s", exc)
        return {"ok": False, "dead": False, "error": str(exc)}
    try:
        data = json.loads((completed.stdout or "").strip() or "{}")
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if completed.returncode != 0 or data.get("dead") is not True:
        data.update(
            ok=False,
            dead=False,
            error=str(data.get("error") or completed.stderr or "job termination failed").strip(),
        )
    return data


def containment_failure(result: Mapping[str, Any]) -> bool:
    boundary = result.get("containment")
    if not isinstance(boundary, Mapping):
        return False
    if boundary.get("external") is True or boundary.get("executed") is not False:
        return False
    if boundary.get("contained") is True:
        return False
    required = boundary.get("unenforced_required")
    return isinstance(required, (list, tuple, set, frozenset)) and bool(required)


def unavailable_execution_tools(
    capability: Mapping[str, Any],
    externally_supported: Sequence[str] = (),
) -> set[str]:
    external = {str(name) for name in externally_supported}
    unavailable: set[str] = set()
    if not capability.get("shell") and "bash" not in external:
        unavailable.add("bash")
    if not capability.get("python") and "python" not in external:
        unavailable.add("python")
    return unavailable
