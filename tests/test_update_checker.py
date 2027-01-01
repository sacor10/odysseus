"""Tests for src/update_checker.py — the GitHub-release update channel."""

import json

import pytest

from src import update_checker as uc


def _release(tag, version_key=None, draft=False, prerelease=False, assets=None):
    return {
        "tag_name": tag,
        "name": f"Odysseus Desktop {tag}",
        "html_url": f"https://github.com/sacor10/odysseus/releases/tag/{tag}",
        "draft": draft,
        "prerelease": prerelease,
        "assets": assets or [],
    }


def test_release_version_filters_by_channel(monkeypatch):
    monkeypatch.setattr(uc, "_CHANNEL", "desktop")
    assert uc._release_version("v1.0.17-desktop") == "1.0.17"
    assert uc._release_version("1.0.17-desktop") == "1.0.17"
    # Plain semver tags are not part of the desktop channel.
    assert uc._release_version("v1.0.17") is None
    assert uc._release_version("v1.0.17-beta") is None
    assert uc._release_version("not-a-version-desktop") is None


def test_release_version_stable_channel_accepts_plain_tags(monkeypatch):
    monkeypatch.setattr(uc, "_CHANNEL", "stable")
    assert uc._release_version("v1.0.17") == "1.0.17"
    assert uc._release_version("v1.0.17-desktop") == "1.0.17"


def test_pick_latest_chooses_highest_semver_and_skips_unusable(monkeypatch):
    monkeypatch.setattr(uc, "_CHANNEL", "desktop")
    releases = [
        _release("v1.0.9-desktop"),
        _release("v1.0.17-desktop"),
        _release("v1.0.16-desktop"),
        _release("v1.0.99-desktop", draft=True),      # drafts never ship
        _release("v1.0.98-desktop", prerelease=True),  # prereleases don't count
        _release("v2.0.0"),                            # wrong channel
        _release("nightly-build"),                     # unparseable
    ]
    picked = uc._pick_latest(releases)
    assert picked is not None
    version, release = picked
    assert version == "1.0.17"
    assert release["tag_name"] == "v1.0.17-desktop"


def test_pick_latest_returns_none_without_matches(monkeypatch):
    monkeypatch.setattr(uc, "_CHANNEL", "desktop")
    assert uc._pick_latest([_release("v1.0.1"), _release("junk")]) is None
    assert uc._pick_latest([]) is None


def test_check_now_reports_update_available(monkeypatch):
    monkeypatch.setattr(uc, "_CHANNEL", "desktop")
    monkeypatch.setattr(uc, "APP_VERSION", "1.0.16")

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return [
                _release("v1.0.17-desktop", assets=[
                    {"name": "Odysseus-Setup.exe",
                     "browser_download_url": "https://example.test/setup.exe"},
                ]),
            ]

    monkeypatch.setattr(uc.httpx, "get", lambda *a, **k: FakeResponse())
    status = uc.check_now()
    assert status["update_available"] is True
    assert status["latest_version"] == "1.0.17"
    assert status["latest_tag"] == "v1.0.17-desktop"
    assert status["release_url"].endswith("/v1.0.17-desktop")
    assert status["download_url"] == "https://example.test/setup.exe"
    assert status["error"] is None


def test_check_now_no_update_when_current_is_newest(monkeypatch):
    monkeypatch.setattr(uc, "_CHANNEL", "desktop")
    monkeypatch.setattr(uc, "APP_VERSION", "9.9.9")

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return [_release("v1.0.17-desktop")]

    monkeypatch.setattr(uc.httpx, "get", lambda *a, **k: FakeResponse())
    status = uc.check_now()
    assert status["update_available"] is False
    assert status["latest_version"] == "1.0.17"


def test_check_now_records_fetch_errors(monkeypatch):
    def boom(*a, **k):
        raise OSError("network down")

    monkeypatch.setattr(uc.httpx, "get", boom)
    status = uc.check_now()
    assert status["error"]
    assert status["update_available"] is False
    assert status["latest_version"] is None


def test_refresh_keeps_last_good_result_on_error(monkeypatch, tmp_path):
    state_path = tmp_path / "update-check.json"
    monkeypatch.setattr(uc, "_STATE_PATH", str(state_path))
    monkeypatch.setattr(uc, "_CHANNEL", "desktop")
    monkeypatch.setattr(uc, "APP_VERSION", "1.0.16")

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return [_release("v1.0.17-desktop")]

    monkeypatch.setattr(uc.httpx, "get", lambda *a, **k: FakeResponse())
    first = uc.refresh()
    assert first["update_available"] is True
    assert state_path.is_file()
    assert json.loads(state_path.read_text())["latest_version"] == "1.0.17"

    def boom(*a, **k):
        raise OSError("offline")

    monkeypatch.setattr(uc.httpx, "get", boom)
    second = uc.refresh()
    # The stale-but-known good result survives; the error is still reported.
    assert second["update_available"] is True
    assert second["latest_version"] == "1.0.17"
    assert second["error"]


def test_disabled_via_env(monkeypatch):
    monkeypatch.setenv("ODYSSEUS_UPDATE_CHECK", "0")
    # _ENABLED is read at import; reload to exercise the env gate.
    import importlib
    reloaded = importlib.reload(uc)
    try:
        assert reloaded.is_enabled() is False
    finally:
        importlib.reload(uc)
