import json

import pytest

from src.desktop_setup import DesktopSetup, DesktopSetupError, load_desktop_setup, save_desktop_setup


def test_fresh_profile_has_no_selected_model(tmp_path):
    assert load_desktop_setup(tmp_path) is None


def test_existing_settings_are_not_migrated_into_an_implicit_choice(tmp_path):
    settings = tmp_path / "settings.json"
    previous = '{"default_model": "old-model", "default_endpoint_id": "old-endpoint"}'
    settings.write_text(previous, encoding="utf-8")

    assert load_desktop_setup(tmp_path) is None
    assert settings.read_text(encoding="utf-8") == previous


@pytest.mark.parametrize("auto_start", [True, False])
def test_explicit_local_choice_round_trips(tmp_path, auto_start):
    model = tmp_path / "model.gguf"
    setup = DesktopSetup(
        source="local_file", model="model.gguf", model_path=str(model), auto_start=auto_start
    )
    save_desktop_setup(setup, tmp_path)
    assert load_desktop_setup(tmp_path) == setup


def test_external_choice_is_bound_to_an_endpoint_without_credentials(tmp_path):
    setup = DesktopSetup(source="cloud", model="example-model", endpoint_id="endpoint-123")
    save_desktop_setup(setup, tmp_path)
    assert load_desktop_setup(tmp_path) == setup
    assert "api_key" not in json.loads((tmp_path / "desktop-setup.json").read_text())


@pytest.mark.parametrize(
    "setup",
    [
        DesktopSetup(source="local_file", model="", model_path=""),
        DesktopSetup(source="local_file", model="model", model_path="relative.gguf"),
        DesktopSetup(source="cloud", model="model", endpoint_id=""),
        DesktopSetup(source="local_server", model="model", endpoint_id="ep", auto_start=True),
    ],
)
def test_invalid_or_disallowed_choices_are_not_saved(tmp_path, setup):
    with pytest.raises(DesktopSetupError):
        save_desktop_setup(setup, tmp_path)
    assert not (tmp_path / "desktop-setup.json").exists()


def test_corrupt_setup_is_reported_instead_of_selecting_a_default(tmp_path):
    (tmp_path / "desktop-setup.json").write_text("{invalid", encoding="utf-8")
    with pytest.raises(DesktopSetupError, match="Cannot read"):
        load_desktop_setup(tmp_path)


def test_future_setup_version_is_not_silently_discarded(tmp_path):
    setup = DesktopSetup(source="cloud", model="model", endpoint_id="endpoint")
    save_desktop_setup(setup, tmp_path)
    path = tmp_path / "desktop-setup.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["version"] = 2
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(DesktopSetupError, match="Unsupported"):
        load_desktop_setup(tmp_path)


@pytest.mark.parametrize(
    ("model", "filename"),
    [("QwEn-model", "model.gguf"), ("model", "QwEn-model.gguf"),
     ("QwQ-32B", "model.gguf"), ("model", "QvQ-72B.gguf")],
)
def test_disallowed_model_name_is_rejected_with_valid_path(tmp_path, model, filename):
    setup = DesktopSetup(
        source="local_file", model=model, model_path=str(tmp_path / filename)
    )
    with pytest.raises(DesktopSetupError, match="not supported"):
        save_desktop_setup(setup, tmp_path)
def test_desktop_model_exclusion_does_not_change_other_deployments(monkeypatch):
    from src.desktop_setup import is_desktop_model_allowed

    monkeypatch.delenv("ODYSSEUS_DESKTOP_LOCAL", raising=False)
    assert is_desktop_model_allowed("Qwen/test")
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    assert not is_desktop_model_allowed("Qwen/test")
    assert not is_desktop_model_allowed("owner/QwQ-32B")
    assert not is_desktop_model_allowed("owner/QvQ-72B")
    assert is_desktop_model_allowed("other/test")


def test_desktop_model_exclusion_blocks_generation_and_picker(monkeypatch):
    from fastapi import HTTPException
    from routes.model_routes import _normalize_model_ids
    from src.llm_core import llm_call

    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    assert _normalize_model_ids(["safe", "Qwen/test"]) == ["safe"]
    with pytest.raises(HTTPException) as error:
        llm_call("http://127.0.0.1:8000", "Qwen/test", [])
    assert error.value.status_code == 400


@pytest.mark.parametrize(
    ("desktop_local", "searxng_instance", "expected"),
    [
        ("1", None, "duckduckgo"),
        ("1", "http://localhost:8080", "searxng"),
        (None, None, "searxng"),
    ],
)
def test_desktop_search_provider_default(monkeypatch, tmp_path, desktop_local, searxng_instance, expected):
    import src.settings as settings_mod

    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", str(tmp_path / "missing-settings.json"))
    if desktop_local is None:
        monkeypatch.delenv("ODYSSEUS_DESKTOP_LOCAL", raising=False)
    else:
        monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", desktop_local)
    if searxng_instance is None:
        monkeypatch.delenv("SEARXNG_INSTANCE", raising=False)
    else:
        monkeypatch.setenv("SEARXNG_INSTANCE", searxng_instance)

    monkeypatch.setattr(settings_mod, "_settings_cache", None)
    assert settings_mod.load_settings()["search_provider"] == expected
    monkeypatch.setattr(settings_mod, "_settings_cache", None)
