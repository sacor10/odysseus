import hashlib
import shutil
import zipfile

import pytest

from src import windows_runtime


@pytest.fixture
def release_archive(tmp_path, monkeypatch):
    archive = tmp_path / "release.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr("llama-server.exe", b"test server")
        out.writestr("ggml.dll", b"test library")
    monkeypatch.setattr(
        windows_runtime, "CPU_ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest()
    )
    download = lambda path: shutil.copyfile(archive, path)
    monkeypatch.setattr(windows_runtime, "_download_cpu_archive", download)
    return archive


def test_install_and_reuse_verified_runtime(tmp_path, release_archive, monkeypatch):
    root = tmp_path / "runtime"
    server = windows_runtime.install_cpu_runtime(root)
    assert server.read_bytes() == b"test server"
    assert (server.parent / "ggml.dll").read_bytes() == b"test library"
    monkeypatch.setattr(
        windows_runtime, "_download_cpu_archive",
        lambda path: pytest.fail("A verified installation should not download again"),
    )
    assert windows_runtime.install_cpu_runtime(root) == server


def test_changed_runtime_is_not_silently_reused(tmp_path, release_archive):
    root = tmp_path / "runtime"
    server = windows_runtime.install_cpu_runtime(root)
    server.write_bytes(b"modified")
    with pytest.raises(windows_runtime.RuntimeInstallError, match="changed"):
        windows_runtime.install_cpu_runtime(root)
    with pytest.raises(windows_runtime.RuntimeInstallError, match="changed"):
        windows_runtime.installed_cpu_runtime(root)


def test_missing_runtime_does_not_trigger_a_download(tmp_path, monkeypatch):
    monkeypatch.setattr(
        windows_runtime, "_download_cpu_archive",
        lambda path: pytest.fail("Checking for a runtime must not download one"),
    )
    assert windows_runtime.installed_cpu_runtime(tmp_path / "runtime") is None


def test_download_digest_failure_does_not_install(tmp_path, release_archive, monkeypatch):
    monkeypatch.setattr(windows_runtime, "CPU_ARCHIVE_SHA256", "0" * 64)
    root = tmp_path / "runtime"
    with pytest.raises(windows_runtime.RuntimeInstallError, match="integrity"):
        windows_runtime.install_cpu_runtime(root)
    assert not (root / f"llama-{windows_runtime.CPU_RELEASE}-cpu").exists()


@pytest.mark.parametrize("name", ["../outside", "/absolute", "C:/outside", r"..\outside"])
def test_archive_cannot_escape_runtime_directory(tmp_path, monkeypatch, name):
    archive = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr("llama-server.exe", b"server")
        out.writestr(name, b"unexpected")
    monkeypatch.setattr(
        windows_runtime, "CPU_ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest()
    )
    monkeypatch.setattr(windows_runtime, "_download_cpu_archive", lambda path: shutil.copyfile(archive, path))
    with pytest.raises(windows_runtime.RuntimeInstallError, match="unsafe path"):
        windows_runtime.install_cpu_runtime(tmp_path / "runtime")
    assert not (tmp_path / "outside").exists()


def test_install_and_reuse_verified_vulkan_runtime(tmp_path, monkeypatch):
    archive = tmp_path / "vulkan.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr("llama-server.exe", b"vulkan server")
        out.writestr("ggml-vulkan.dll", b"vulkan library")
    monkeypatch.setattr(
        windows_runtime, "VULKAN_ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest()
    )
    monkeypatch.setattr(
        windows_runtime, "_download_vulkan_archive", lambda path: shutil.copyfile(archive, path)
    )
    root = tmp_path / "runtime"
    server = windows_runtime.install_vulkan_runtime(root)
    assert server.parent.name == f"llama-{windows_runtime.VULKAN_RELEASE}-vulkan"
    assert server.read_bytes() == b"vulkan server"
    assert (server.parent / "ggml-vulkan.dll").read_bytes() == b"vulkan library"
    monkeypatch.setattr(
        windows_runtime, "_download_vulkan_archive",
        lambda path: pytest.fail("A verified Vulkan installation should not download again"),
    )
    assert windows_runtime.install_runtime(root, "vulkan") == server
    assert windows_runtime.installed_managed_runtimes(root) == {"vulkan": server, "cpu": None}

    server.write_bytes(b"tampered")
    with pytest.raises(windows_runtime.RuntimeInstallError, match="changed"):
        windows_runtime.installed_vulkan_runtime(root)


def test_insufficient_disk_space_blocks_runtime_download(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        windows_runtime.shutil, "disk_usage",
        lambda path: SimpleNamespace(total=1000, used=900, free=1024),
    )
    monkeypatch.setattr(
        windows_runtime, "_download_cpu_archive",
        lambda path: pytest.fail("Should not download when disk space is insufficient"),
    )
    with pytest.raises(windows_runtime.RuntimeInstallError, match="disk space"):
        windows_runtime.install_cpu_runtime(tmp_path / "runtime")


def test_unsupported_runtime_variant_rejected(tmp_path):
    with pytest.raises(windows_runtime.RuntimeInstallError, match="Unsupported runtime"):
        windows_runtime.installed_runtime(tmp_path, "rocm")
    with pytest.raises(windows_runtime.RuntimeInstallError, match="Unsupported runtime"):
        windows_runtime.install_runtime(tmp_path, "rocm")


def test_detect_windows_hardware_reports_fields_safely(tmp_path, monkeypatch):
    windows_runtime._reset_hardware_cache()
    monkeypatch.setattr(windows_runtime, "_detect_ram_gb", lambda: 64.0)
    monkeypatch.setattr(windows_runtime, "_detect_nvidia_gpu", lambda: ("NVIDIA Test GPU", 24.0))
    info = windows_runtime.detect_windows_hardware(tmp_path / "models")
    assert info["ram_gb"] == 64.0
    assert info["gpu_name"] == "NVIDIA Test GPU"
    assert info["gpu_vram_gb"] == 24.0
    assert info["gpu_detected"] is True
    assert info["vulkan_recommended"] is True
    assert isinstance(info["free_disk_gb"], float)
    windows_runtime._reset_hardware_cache()
