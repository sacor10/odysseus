"""Periodic update-channel check against GitHub releases.

Desktop updates ship as ``v<VERSION>-<channel>`` GitHub releases (the setup
wizard exe is the only asset users need). This module subscribes to that
channel: a background loop polls the releases API at a configurable interval
while the app is open, caches the result in DATA_DIR so restarts keep the
last-known status, and exposes it through ``GET /api/update`` for the
frontend to surface an "update available" affordance.

Configuration (all optional):

- ``ODYSSEUS_UPDATE_CHECK`` — set to ``0``/``false``/``no``/``off`` to disable.
- ``ODYSSEUS_UPDATE_REPO`` — ``owner/name``, default ``sacor10/odysseus``.
- ``ODYSSEUS_UPDATE_CHANNEL`` — release tag suffix, default ``desktop``.
  ``stable``/``all`` disables suffix filtering.
- ``ODYSSEUS_UPDATE_CHECK_INTERVAL_SECONDS`` — poll interval, default 3600.
- ``ODYSSEUS_UPDATE_CHECK_TIMEOUT_SECONDS`` — per-request timeout, default 15.
"""

import asyncio
import json
import logging
import os
import re
import threading
import time
from typing import Any, Optional

import httpx

from src.constants import APP_VERSION, DATA_DIR

logger = logging.getLogger(__name__)

_REPO = (os.getenv("ODYSSEUS_UPDATE_REPO", "sacor10/odysseus") or "sacor10/odysseus").strip().strip("/")
_ENABLED = str(os.getenv("ODYSSEUS_UPDATE_CHECK", "1")).strip().lower() not in {"0", "false", "no", "off"}
_CHANNEL = (os.getenv("ODYSSEUS_UPDATE_CHANNEL", "desktop") or "desktop").strip().lower()
_INTERVAL_SECONDS = float(os.getenv("ODYSSEUS_UPDATE_CHECK_INTERVAL_SECONDS", "3600") or 3600)
_TIMEOUT_SECONDS = float(os.getenv("ODYSSEUS_UPDATE_CHECK_TIMEOUT_SECONDS", "15") or 15)
# First check runs shortly after boot so startup is not competing with it.
_INITIAL_DELAY_SECONDS = 45.0
_ERROR_BACKOFF_SECONDS = 300.0

_STATE_PATH = os.path.join(DATA_DIR, "update-check.json")
_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]*)?$")

_lock = threading.Lock()
_state: dict[str, Any] = {
    "checked_at": None,
    "channel": _CHANNEL,
    "current_version": APP_VERSION,
    "latest_version": None,
    "latest_tag": None,
    "release_name": None,
    "release_url": None,
    "download_url": None,
    "update_available": False,
    "error": None,
}


def _semver_key(version: str) -> Optional[tuple[int, int, int]]:
    match = _TAG_RE.match(version.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _release_version(tag_name: str) -> Optional[str]:
    """Return the bare semver for a channel-matching tag, else None."""
    tag = (tag_name or "").strip()
    if _CHANNEL not in ("", "stable", "all"):
        suffix = f"-{_CHANNEL}"
        if not tag.lower().endswith(suffix):
            return None
        tag = tag[: -len(suffix)]
    tag = tag.lstrip("vV")
    match = _TAG_RE.match(tag)
    if not match:
        return None
    return ".".join(match.groups()[:3])


def _pick_latest(releases: list[dict]) -> Optional[tuple[str, dict]]:
    best: Optional[tuple[tuple[int, int, int], str, dict]] = None
    for release in releases:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        version = _release_version(str(release.get("tag_name") or ""))
        if not version:
            continue
        key = _semver_key(version)
        if key is None:
            continue
        if best is None or key > best[0]:
            best = (key, version, release)
    if best is None:
        return None
    return best[1], best[2]


def _setup_download_url(release: dict) -> Optional[str]:
    for asset in release.get("assets") or []:
        if isinstance(asset, dict) and asset.get("name") == "Odysseus-Setup.exe":
            url = asset.get("browser_download_url")
            if url:
                return url
    return None


def _load_persisted_state() -> None:
    try:
        with open(_STATE_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            for key in ("checked_at", "latest_version", "latest_tag", "release_name",
                        "release_url", "download_url", "error"):
                if key in saved:
                    _state[key] = saved[key]
            _state["update_available"] = bool(saved.get("update_available"))
    except Exception:
        pass


def _persist_state() -> None:
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = _STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_state, f)
        os.replace(tmp, _STATE_PATH)
    except Exception as e:
        logger.debug("update-check state persist failed: %s", e)


def check_now() -> dict[str, Any]:
    """Fetch the releases feed and return the freshest status payload."""
    current_key = _semver_key(APP_VERSION) or (0, 0, 0)
    status = {
        "checked_at": time.time(),
        "channel": _CHANNEL,
        "current_version": APP_VERSION,
        "latest_version": None,
        "latest_tag": None,
        "release_name": None,
        "release_url": None,
        "download_url": None,
        "update_available": False,
        "error": None,
    }
    url = f"https://api.github.com/repos/{_REPO}/releases?per_page=50"
    try:
        resp = httpx.get(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=_TIMEOUT_SECONDS,
            follow_redirects=True,
        )
        resp.raise_for_status()
        payload = resp.json()
    except Exception as e:
        status["error"] = f"{type(e).__name__}: {e}"
        return status

    if not isinstance(payload, list):
        status["error"] = "unexpected releases payload"
        return status

    picked = _pick_latest(payload)
    if picked is None:
        status["error"] = f"no published releases found for channel '{_CHANNEL}'"
        return status

    latest_version, release = picked
    latest_key = _semver_key(latest_version) or (0, 0, 0)
    status.update(
        latest_version=latest_version,
        latest_tag=release.get("tag_name"),
        release_name=release.get("name") or release.get("tag_name"),
        release_url=release.get("html_url"),
        download_url=_setup_download_url(release),
        update_available=latest_key > current_key,
    )
    return status


def refresh() -> dict[str, Any]:
    """Run a check, merge the result into cached state, and persist it."""
    fresh = check_now()
    with _lock:
        # Keep the previous good result visible when a refresh fails; the
        # error field still reports that the latest attempt failed.
        if fresh.get("error") and _state.get("latest_version"):
            fresh["latest_version"] = _state["latest_version"]
            fresh["latest_tag"] = _state["latest_tag"]
            fresh["release_name"] = _state["release_name"]
            fresh["release_url"] = _state["release_url"]
            fresh["download_url"] = _state["download_url"]
            fresh["update_available"] = _state["update_available"]
        _state.update(fresh)
        _state["current_version"] = APP_VERSION
        snapshot = dict(_state)
    _persist_state()
    return snapshot


def get_status() -> dict[str, Any]:
    with _lock:
        return dict(_state)


def is_enabled() -> bool:
    return _ENABLED


def seconds_until_next_check() -> float:
    checked_at = _state.get("checked_at")
    if not checked_at:
        return 0.0
    return max(0.0, _INTERVAL_SECONDS - (time.time() - float(checked_at)))


async def update_check_loop() -> None:
    """Background poller: check shortly after boot, then on the interval."""
    try:
        await asyncio.sleep(_INITIAL_DELAY_SECONDS)
        while True:
            try:
                await asyncio.to_thread(refresh)
            except Exception as e:
                logger.warning("Update check failed: %s", e)
                await asyncio.sleep(_ERROR_BACKOFF_SECONDS)
                continue
            await asyncio.sleep(_INTERVAL_SECONDS)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning("Update check loop exited: %s", e)


_load_persisted_state()
