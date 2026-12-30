import hashlib
from types import SimpleNamespace

import pytest

import src.desktop_download as download


@pytest.fixture
def repository(monkeypatch):
    seen = []
    digest = hashlib.sha256(b"gguf").hexdigest()
    model = SimpleNamespace(
        sha="revision-1",
        card_data=SimpleNamespace(license="test-license"),
        siblings=[
            SimpleNamespace(rfilename="model.gguf", size=4, lfs=SimpleNamespace(sha256=digest)),
            SimpleNamespace(rfilename="unverified.gguf", size=4, lfs=None),
            SimpleNamespace(rfilename="Qwen-model.gguf", size=4, lfs=SimpleNamespace(sha256=digest)),
            SimpleNamespace(rfilename="QwQ-32B.gguf", size=4, lfs=SimpleNamespace(sha256=digest)),
            SimpleNamespace(rfilename="../escape.gguf", size=4, lfs=SimpleNamespace(sha256=digest)),
            SimpleNamespace(rfilename="model-00001-of-00002.gguf", size=4, lfs=SimpleNamespace(sha256=digest)),
        ],
    )
    def model_info(*args, **kwargs):
        seen.append((args, kwargs))
        return model
    monkeypatch.setattr(download, "HfApi", lambda: SimpleNamespace(model_info=model_info))
    monkeypatch.setattr(download, "find_local_desktop_model", lambda **kwargs: None)
    return seen


def test_inspection_requires_public_safe_non_qwen_files(repository):
    info = download.inspect_public_model("owner/model")
    assert info["files"] == [{"name": "model.gguf", "size": 4, "sha256": hashlib.sha256(b"gguf").hexdigest()}]
    assert info["license"] == "test-license"
    assert repository[0][1]["token"] is False
    with pytest.raises(download.ModelDownloadError):
        download.inspect_public_model("owner/Qwen")
    with pytest.raises(download.ModelDownloadError):
        download.inspect_public_model("owner/QwQ-32B")
    with pytest.raises(download.ModelDownloadError):
        download.inspect_public_model("../escape")


def test_download_requires_same_revision_and_selected_file(repository, monkeypatch, tmp_path):
    calls = []
    def fake_download(**kwargs):
        calls.append(kwargs)
        path = kwargs["local_dir"] / kwargs["filename"]
        path.write_bytes(b"gguf")
        return str(path)
    monkeypatch.setattr(download, "hf_hub_download", fake_download)
    with pytest.raises(download.ModelDownloadError, match="changed"):
        download.download_public_model("owner/model", "old", "model.gguf", tmp_path)
    with pytest.raises(download.ModelDownloadError, match="available"):
        download.download_public_model("owner/model", "revision-1", "../escape.gguf", tmp_path)
    assert calls == []
    path = download.download_public_model("owner/model", "revision-1", "model.gguf", tmp_path)
    assert path.read_bytes() == b"gguf"
    assert calls[0]["revision"] == "revision-1"
    assert calls[0]["token"] is False


def test_download_rejects_mismatched_size(repository, monkeypatch, tmp_path):
    def fake_download(**kwargs):
        path = kwargs["local_dir"] / kwargs["filename"]
        path.write_bytes(b"x")
        return path
    monkeypatch.setattr(download, "hf_hub_download", fake_download)
    with pytest.raises(download.ModelDownloadError, match="size"):
        download.download_public_model("owner/model", "revision-1", "model.gguf", tmp_path)


def test_download_rejects_same_size_corrupt_content(repository, monkeypatch, tmp_path):
    def fake_download(**kwargs):
        path = kwargs["local_dir"] / kwargs["filename"]
        path.write_bytes(b"bad!")
        return path
    monkeypatch.setattr(download, "hf_hub_download", fake_download)
    with pytest.raises(download.ModelDownloadError, match="hash"):
        download.download_public_model("owner/model", "revision-1", "model.gguf", tmp_path)


def test_download_reuses_an_existing_local_file(repository, monkeypatch, tmp_path):
    digest = hashlib.sha256(b"gguf").hexdigest()
    existing = tmp_path / "cached" / "model.gguf"
    existing.parent.mkdir()
    existing.write_bytes(b"gguf")
    monkeypatch.setattr(
        download, "find_local_desktop_model",
        lambda **kwargs: {"path": str(existing), "name": "model.gguf", "size": 4, "repo_id": "owner/model"},
    )
    calls = []
    monkeypatch.setattr(download, "hf_hub_download", lambda **kwargs: calls.append(kwargs))
    path = download.download_public_model("owner/model", "revision-1", "model.gguf", tmp_path / "models")
    assert path == existing.resolve()
    assert calls == []
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest()
