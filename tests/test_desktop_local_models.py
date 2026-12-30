from pathlib import Path

from src.desktop_local_models import find_local_desktop_model, list_local_desktop_models


def test_lists_setup_and_huggingface_gguf_files(monkeypatch, tmp_path):
    models_dir = tmp_path / "models"
    setup_file = models_dir / "owner--setup-model" / "setup.gguf"
    setup_file.parent.mkdir(parents=True)
    setup_file.write_bytes(b"setup")

    hub = tmp_path / "hf-hub"
    cached = hub / "models--mistralai--Ministral-3-8B-Instruct-2512-GGUF" / "snapshots" / "abc" / "Ministral-Q4.gguf"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"cached-model")
    projector = cached.parent / "mmproj-model.gguf"
    projector.write_bytes(b"proj")
    incomplete = hub / "models--owner--partial" / "snapshots" / "abc" / "partial.gguf.incomplete"
    incomplete.parent.mkdir(parents=True)
    incomplete.write_bytes(b"nope")

    monkeypatch.setattr("src.desktop_local_models.huggingface_hub_dirs", lambda: [hub])
    models = list_local_desktop_models(models_dir)
    names = {item["name"] for item in models}
    assert names == {"setup.gguf", "Ministral-Q4.gguf"}
    match = find_local_desktop_model(
        repo_id="mistralai/Ministral-3-8B-Instruct-2512-GGUF",
        filename="Ministral-Q4.gguf",
        models_dir=models_dir,
    )
    assert match is not None
    assert Path(match["path"]) == cached.resolve()
    assert match["source"] == "huggingface"


def test_prohibited_and_missing_files_are_ignored(monkeypatch, tmp_path):
    models_dir = tmp_path / "models"
    blocked = models_dir / "Qwen-model.gguf"
    models_dir.mkdir()
    blocked.write_bytes(b"nope")
    monkeypatch.setattr("src.desktop_local_models.huggingface_hub_dirs", lambda: [])
    assert list_local_desktop_models(models_dir) == []
    assert find_local_desktop_model(repo_id="owner/model", filename="missing.gguf", models_dir=models_dir) is None
