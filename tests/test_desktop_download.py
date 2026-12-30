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


def test_search_public_gguf_models_filters_and_estimates_fit(monkeypatch):
    seen = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return [
                {"id": "bartowski/Mistral-Nemo-Instruct-2407-GGUF", "downloads": 50000, "likes": 300, "pipeline_tag": "text-generation"},
                {"id": "bartowski/google_gemma-3-12b-it-GGUF", "downloads": 40000, "likes": 250, "pipeline_tag": "image-text-to-text"},
                {"id": "owner/MoE-35B-A3B-GGUF", "downloads": 20000, "likes": 120, "pipeline_tag": "text-generation"},
                {"id": "owner/Huge-70B-GGUF", "downloads": 15000, "likes": 90, "pipeline_tag": "text-generation"},
                {"id": "owner/Gated-8B-GGUF", "gated": True, "pipeline_tag": "text-generation"},
                {"id": "owner/Private-8B-GGUF", "private": True, "pipeline_tag": "text-generation"},
                {"id": "Qwen/Qwen2.5-7B-GGUF", "pipeline_tag": "text-generation"},
                {"id": "owner/QwQ-32B-GGUF", "pipeline_tag": "text-generation"},
                {"id": "owner/QvQ-72B-GGUF", "pipeline_tag": "text-generation"},
                {"id": "owner/Chat-LoRA-GGUF", "pipeline_tag": "text-generation"},
                {"id": "owner/Kokoro-TTS-GGUF", "pipeline_tag": "text-to-speech"},
                {"id": "owner/BGE-Embed-GGUF", "pipeline_tag": "feature-extraction"},
                {"id": "no-slash-repo", "pipeline_tag": "text-generation"},
            ]

    def fake_get(url, params=None, timeout=None):
        seen["url"] = url
        seen["params"] = params
        return FakeResponse()

    monkeypatch.setattr(download.httpx, "get", fake_get)
    result = download.search_public_gguf_models(
        search="chat",
        sort="downloads",
        limit=10,
        hardware={"gpu_vram_gb": 16.0, "ram_gb": 32.0},
    )

    assert seen["params"]["filter"] == "gguf"
    assert seen["params"]["sort"] == "downloads"
    assert seen["params"]["search"] == "chat"
    assert "pipeline_tag" not in seen["params"]

    by_repo = {m["repository"]: m for m in result["models"]}
    assert set(by_repo) == {
        "bartowski/Mistral-Nemo-Instruct-2407-GGUF",
        "bartowski/google_gemma-3-12b-it-GGUF",
        "owner/MoE-35B-A3B-GGUF",
        "owner/Huge-70B-GGUF",
    }
    assert by_repo["bartowski/google_gemma-3-12b-it-GGUF"]["params_b"] == 12.0
    assert by_repo["bartowski/google_gemma-3-12b-it-GGUF"]["fit"] == "gpu"
    assert by_repo["owner/MoE-35B-A3B-GGUF"]["params_b"] == 35.0
    assert by_repo["owner/MoE-35B-A3B-GGUF"]["fit"] == "ram"
    assert by_repo["owner/Huge-70B-GGUF"]["params_b"] == 70.0
    assert by_repo["owner/Huge-70B-GGUF"]["fit"] == "tight"
