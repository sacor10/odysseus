"""Install user-approved, integrity-pinned Windows CPU or Vulkan model runtimes."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from core.atomic_io import atomic_write_json


CPU_RELEASE = "b13584"
CPU_ARCHIVE_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/"
    "b13584/llama-b13584-bin-win-cpu-x64.zip"
)
CPU_ARCHIVE_SHA256 = "c426241493830c3368b9398195ebdc10a43d9bc7acd7b94f075de73bb03f7145"

VULKAN_RELEASE = "b13584"
VULKAN_ARCHIVE_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/"
    "b13584/llama-b13584-bin-win-vulkan-x64.zip"
)
VULKAN_ARCHIVE_SHA256 = "7d4e626f47b5e200819ab21745386cd745dbcf0e8fc5015418ee30740eb5cf0f"

_MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
_MAX_EXTRACTED_BYTES = 300 * 1024 * 1024
_MIN_FREE_RUNTIME_BYTES = _MAX_ARCHIVE_BYTES + _MAX_EXTRACTED_BYTES
_MANIFEST = ".odysseus-runtime.json"

_hardware_cache: dict | None = None


class RuntimeInstallError(RuntimeError):
    """The selected runtime could not be installed or verified."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_archive(url: str, path: Path) -> None:
    request = urllib.request.Request(
        url, headers={"User-Agent": "Odysseus-Windows-Setup"}
    )
    with urllib.request.urlopen(request, timeout=60) as response, path.open("wb") as target:
        size = 0
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            if size > _MAX_ARCHIVE_BYTES:
                raise RuntimeInstallError("The runtime download is larger than expected.")
            target.write(chunk)


def _download_cpu_archive(path: Path) -> None:
    _download_archive(CPU_ARCHIVE_URL, path)


def _download_vulkan_archive(path: Path) -> None:
    _download_archive(VULKAN_ARCHIVE_URL, path)


def _archive_path(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if (
        not name
        or "\\" in name
        or ":" in name
        or "\x00" in name
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise RuntimeInstallError("The runtime archive contains an unsafe path.")
    return path


def _verify_installed_runtime(
    directory: Path, expected_archive_sha256: str = CPU_ARCHIVE_SHA256
) -> Path:
    try:
        if directory.is_symlink() or (
            getattr(directory.lstat(), "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise RuntimeInstallError("The installed runtime directory is a link.")
        manifest = json.loads((directory / _MANIFEST).read_text(encoding="utf-8"))
        if (
            not isinstance(manifest, dict)
            or manifest.get("archive_sha256") != expected_archive_sha256
            or not isinstance(manifest.get("files"), dict)
            or not manifest["files"]
        ):
            raise RuntimeInstallError("The installed runtime manifest is invalid.")
        expected = manifest["files"]
        actual = set()
        for path in directory.rglob("*"):
            if path.is_symlink() or (
                getattr(path.lstat(), "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            ):
                raise RuntimeInstallError("The installed runtime contains a link.")
            relative = path.relative_to(directory).as_posix()
            if path.is_file() and relative != _MANIFEST:
                actual.add(relative)
        if actual != set(expected):
            raise RuntimeInstallError("The installed runtime files have changed.")
        for name, digest in expected.items():
            path = directory.joinpath(*_archive_path(name).parts)
            if not isinstance(digest, str) or _sha256(path) != digest:
                raise RuntimeInstallError("The installed runtime files have changed.")
        server = directory / "llama-server.exe"
        if not server.is_file() or "llama-server.exe" not in expected:
            raise RuntimeInstallError("The installed runtime has no llama-server.exe.")
        return server
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeInstallError(f"Cannot verify the installed runtime: {exc}") from exc


def _install_runtime_archive(
    install_root: str | os.PathLike[str],
    *,
    dir_name: str,
    expected_sha256: str,
    downloader,
) -> Path:
    root = Path(install_root)
    destination = root / dir_name
    if destination.exists():
        return _verify_installed_runtime(destination, expected_sha256)
    try:
        root.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(root).free < _MIN_FREE_RUNTIME_BYTES:
            raise RuntimeInstallError(
                "There is not enough free disk space to install the local model runtime."
            )
        with tempfile.TemporaryDirectory(prefix=".odysseus-runtime-", dir=root) as temp:
            temporary = Path(temp)
            archive = temporary / "runtime.zip"
            downloader(archive)
            if _sha256(archive) != expected_sha256:
                raise RuntimeInstallError("The runtime download failed integrity verification.")
            payload = temporary / "payload"
            payload.mkdir()
            files: dict[str, str] = {}
            file_names: set[str] = set()
            total = 0
            with zipfile.ZipFile(archive) as source:
                for info in source.infolist():
                    relative = _archive_path(info.filename)
                    if stat.S_ISLNK(info.external_attr >> 16):
                        raise RuntimeInstallError("The runtime archive contains a link.")
                    if info.flag_bits & 1 or info.compress_type not in {
                        zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED,
                    }:
                        raise RuntimeInstallError("The runtime archive uses an unsupported format.")
                    if info.is_dir():
                        continue
                    name = relative.as_posix()
                    if name.casefold() in file_names or name.casefold() == _MANIFEST.casefold():
                        raise RuntimeInstallError("The runtime archive has duplicate files.")
                    file_names.add(name.casefold())
                    total += info.file_size
                    if total > _MAX_EXTRACTED_BYTES:
                        raise RuntimeInstallError("The runtime archive is larger than expected.")
                    output = payload.joinpath(*relative.parts)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with source.open(info) as src, output.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                    files[name] = _sha256(output)
            atomic_write_json(
                str(payload / _MANIFEST),
                {"archive_sha256": expected_sha256, "files": files},
                indent=2,
            )
            _verify_installed_runtime(payload, expected_sha256)
            os.rename(payload, destination)
    except RuntimeInstallError:
        raise
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise RuntimeInstallError(f"Could not install the local model runtime: {exc}") from exc
    return _verify_installed_runtime(destination, expected_sha256)


def installed_cpu_runtime(install_root: str | os.PathLike[str]) -> Path | None:
    destination = Path(install_root) / f"llama-{CPU_RELEASE}-cpu"
    if not destination.exists():
        return None
    return _verify_installed_runtime(destination, CPU_ARCHIVE_SHA256)


def install_cpu_runtime(install_root: str | os.PathLike[str]) -> Path:
    """Download and install the pinned CPU release after the caller obtains consent."""
    return _install_runtime_archive(
        install_root,
        dir_name=f"llama-{CPU_RELEASE}-cpu",
        expected_sha256=CPU_ARCHIVE_SHA256,
        downloader=_download_cpu_archive,
    )


def installed_vulkan_runtime(install_root: str | os.PathLike[str]) -> Path | None:
    destination = Path(install_root) / f"llama-{VULKAN_RELEASE}-vulkan"
    if not destination.exists():
        return None
    return _verify_installed_runtime(destination, VULKAN_ARCHIVE_SHA256)


def install_vulkan_runtime(install_root: str | os.PathLike[str]) -> Path:
    """Download and install the pinned Vulkan GPU release after the caller obtains consent."""
    return _install_runtime_archive(
        install_root,
        dir_name=f"llama-{VULKAN_RELEASE}-vulkan",
        expected_sha256=VULKAN_ARCHIVE_SHA256,
        downloader=_download_vulkan_archive,
    )


def installed_runtime(install_root: str | os.PathLike[str], variant: str = "cpu") -> Path | None:
    if variant == "cpu":
        return installed_cpu_runtime(install_root)
    if variant == "vulkan":
        return installed_vulkan_runtime(install_root)
    raise RuntimeInstallError(f"Unsupported runtime variant: {variant}")


def install_runtime(install_root: str | os.PathLike[str], variant: str = "cpu") -> Path:
    if variant == "cpu":
        return install_cpu_runtime(install_root)
    if variant == "vulkan":
        return install_vulkan_runtime(install_root)
    raise RuntimeInstallError(f"Unsupported runtime variant: {variant}")


def installed_managed_runtimes(install_root: str | os.PathLike[str]) -> dict[str, Path | None]:
    return {
        "vulkan": installed_vulkan_runtime(install_root),
        "cpu": installed_cpu_runtime(install_root),
    }


def _reset_hardware_cache() -> None:
    global _hardware_cache
    _hardware_cache = None


def _detect_ram_gb() -> float | None:
    if os.name != "nt":
        return None
    try:
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = _MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return round(status.ullTotalPhys / (1024 ** 3), 1)
    except Exception:
        return None


def _detect_nvidia_gpu() -> tuple[str | None, float | None]:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None, None
        first_line = result.stdout.strip().splitlines()[0]
        parts = [part.strip() for part in first_line.rsplit(",", 1)]
        name = parts[0] or None
        vram_gb = None
        if len(parts) == 2:
            try:
                vram_gb = round(float(parts[1]) / 1024.0, 1)
            except ValueError:
                vram_gb = None
        return name, vram_gb
    except Exception:
        return None, None


def _nearest_existing_ancestor(path: str | os.PathLike[str] | None) -> Path:
    candidate = Path(path) if path is not None else Path.home()
    try:
        candidate = candidate.resolve()
    except OSError:
        candidate = Path(os.path.abspath(str(candidate)))
    while not candidate.exists() and candidate.parent != candidate:
        candidate = candidate.parent
    return candidate


def _detect_free_disk_gb(models_dir: str | os.PathLike[str] | None) -> float | None:
    try:
        anchor = _nearest_existing_ancestor(models_dir)
        return round(shutil.disk_usage(anchor).free / (1024 ** 3), 1)
    except Exception:
        return None


def detect_windows_hardware(models_dir: str | os.PathLike[str] | None = None) -> dict:
    """Detect basic local hardware info for desktop setup without raising."""
    global _hardware_cache
    if _hardware_cache is None:
        ram_gb = _detect_ram_gb()
        gpu_name, gpu_vram_gb = _detect_nvidia_gpu()
        gpu_detected = bool(gpu_name)
        vulkan_dll = (
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "vulkan-1.dll"
        )
        vulkan_dll_present = vulkan_dll.is_file() if os.name == "nt" else False
        vulkan_recommended = bool(gpu_detected and (vulkan_dll_present or gpu_vram_gb))
        _hardware_cache = {
            "ram_gb": ram_gb,
            "gpu_name": gpu_name,
            "gpu_vram_gb": gpu_vram_gb,
            "gpu_detected": gpu_detected,
            "vulkan_recommended": vulkan_recommended,
        }
    return {
        **_hardware_cache,
        "free_disk_gb": _detect_free_disk_gb(models_dir),
    }
