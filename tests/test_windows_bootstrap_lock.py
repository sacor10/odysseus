import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_windows_lock_tracks_source_requirements():
    root = Path(__file__).resolve().parents[1]
    contents = (root / "requirements.txt").read_bytes().replace(b"\r\n", b"\n")
    digest = hashlib.sha256(contents).hexdigest().upper()
    header = (root / "requirements-windows-lock.txt").read_text(encoding="utf-8").splitlines()[0]
    assert header == f"# requirements.txt SHA256 (LF): {digest}"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows bootstrap uses PowerShell")
def test_windows_bootstrap_rejects_stale_lock_before_creating_venv(tmp_path):
    root = Path(__file__).resolve().parents[1]
    for name in ("launch-windows.ps1", "requirements-windows-lock.txt"):
        shutil.copy2(root / name, tmp_path / name)
    requirements = (root / "requirements.txt").read_text(encoding="utf-8")
    (tmp_path / "requirements.txt").write_text(requirements + "\n# changed\n", encoding="utf-8")

    result = subprocess.run(
        [
            "powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(tmp_path / "launch-windows.ps1"),
        ],
        cwd=tmp_path,
        input="\n",
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode != 0
    assert "changed without a matching Windows dependency lock" in result.stdout
    assert not (tmp_path / "venv").exists()
