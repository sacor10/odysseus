"""Desktop setup wizard: compile the real SetupCore.cs and exercise download, verify and install."""

import hashlib
import http.server
import io
import os
import re
import subprocess
import threading
import uuid
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Uses the Windows .NET Framework compiler and registry")

INSTALLER = Path(__file__).resolve().parents[1] / "desktop-maui" / "installer"

HARNESS = """
using System;
using System.IO;
using System.Threading;
class Harness {
    static int Main(string[] a) {
        PayloadInfo p = new PayloadInfo { Url = a[0], FileName = "payload.zip", Sha256 = a[1], Size = Int64.Parse(a[2]) };
        InstallTarget t = new InstallTarget {
            InstallDir = a[5], RegistryPath = a[6], ProgramsDir = a[7], DesktopDir = a[7],
            DesktopShortcut = false, Version = "9.9" };
        try {
            using (FileStream s = SetupCore.OpenVerifiedPayload(p, a[3], a[4], delegate(long n) { }, delegate { }, CancellationToken.None))
                SetupCore.Install(s, t, delegate(double f) { });
            SetupCore.DeleteCachedPayload(p, a[4]);
            Console.WriteLine("INSTALLED");
            return 0;
        } catch (IOException ex) {
            Console.WriteLine("IOERROR:" + ex.Message);
            return 2;
        }
    }
}
"""


def _zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def harness(tmp_path_factory):
    folder = tmp_path_factory.mktemp("setup-core")
    source = folder / "Harness.cs"
    source.write_text(HARNESS, encoding="utf-8")
    exe = folder / "harness.exe"
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    subprocess.run(
        [str(compiler), "/nologo", "/codepage:65001", f"/out:{exe}", "/reference:System.IO.Compression.dll",
         str(INSTALLER / "SetupCore.cs"), str(source)],
        check=True, capture_output=True, text=True,
    )
    return exe


@pytest.fixture
def server():
    """Serves `body`; the first `drops` responses are cut off halfway."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            state = self.server.state
            requested = self.headers.get("Range")
            state["ranges"].append(requested)
            start = int(re.match(r"bytes=(\d+)-", requested).group(1)) if requested else 0
            body = state["body"][start:]
            self.send_response(206 if requested else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if state["drops"] > 0:
                state["drops"] -= 1
                body = body[: len(body) // 2]
            self.wfile.write(body)
            self.close_connection = True

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.state = {"body": b"", "drops": 0, "ranges": []}
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def run(harness, server, tmp_path):
    import winreg

    reg_key = rf"Software\OdysseusTest-{uuid.uuid4().hex}"
    for name in ("beside", "programs"):
        (tmp_path / name).mkdir()

    def _run(expected):
        return subprocess.run(
            [str(harness), f"http://127.0.0.1:{server.server_port}/payload.zip",
             hashlib.sha256(expected).hexdigest(), str(len(expected)),
             str(tmp_path / "beside"), str(tmp_path / "cache"), str(tmp_path / "app"),
             reg_key, str(tmp_path / "programs")],
            capture_output=True, text=True, timeout=60,
        )

    _run.reg_key = reg_key
    yield _run
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, reg_key)
    except FileNotFoundError:
        pass


APP = {"Odysseus.exe": b"app" * 200_000, "sub/lib.dll": b"lib", "Uninstall.exe": b"un"}


def test_interrupted_download_resumes_and_installs(run, server, tmp_path):
    import winreg

    server.state.update(body=_zip(APP), drops=1)
    result = run(server.state["body"])

    assert result.stdout.strip() == "INSTALLED", result.stdout + result.stderr
    assert server.state["ranges"][0] is None
    assert server.state["ranges"][1].startswith("bytes=")
    assert (tmp_path / "app" / "Odysseus.exe").read_bytes() == APP["Odysseus.exe"]
    assert (tmp_path / "app" / "sub" / "lib.dll").read_bytes() == b"lib"
    assert (tmp_path / "programs" / "Odysseus.lnk").is_file()
    assert not (tmp_path / "cache").exists()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run.reg_key) as key:
        assert winreg.QueryValueEx(key, "InstallLocation")[0] == str(tmp_path / "app")
        assert winreg.QueryValueEx(key, "DisplayVersion")[0] == "9.9"


def test_matching_archive_beside_setup_installs_offline(run, server, tmp_path):
    body = _zip(APP)
    (tmp_path / "beside" / "payload.zip").write_bytes(body)

    assert run(body).stdout.strip() == "INSTALLED"
    assert server.state["ranges"] == []
    assert (tmp_path / "beside" / "payload.zip").is_file()


def test_tampered_download_is_never_installed(run, server, tmp_path):
    expected = _zip(APP)
    server.state["body"] = expected[:-1] + bytes([expected[-1] ^ 1])

    result = run(expected)
    assert result.returncode == 2
    assert "did not match" in result.stdout
    assert not (tmp_path / "app").exists()


def test_archive_cannot_write_outside_install_dir(run, server, tmp_path):
    server.state["body"] = _zip({"../evil.txt": b"x"})

    result = run(server.state["body"])
    assert result.returncode == 2
    assert "unsafe archive path" in result.stdout
    assert not (tmp_path / "evil.txt").exists()


def test_uninstaller_compiles():
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    out = Path(os.environ["TEMP"]) / f"OdysseusUninstall-{uuid.uuid4().hex}.exe"
    try:
        subprocess.run(
            [str(compiler), "/nologo", "/target:winexe", f"/out:{out}",
             "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
             "/reference:Microsoft.CSharp.dll", str(INSTALLER / "MauiUninstall.cs")],
            check=True, capture_output=True, text=True,
        )
    finally:
        out.unlink(missing_ok=True)


def test_wizard_is_dpi_aware_and_keeps_payload_out_of_the_exe():
    manifest = (INSTALLER / "Setup.manifest").read_text(encoding="utf-8")
    assert "PerMonitorV2" in manifest
    assert 'level="asInvoker"' in manifest

    build = (INSTALLER.parent / "build-maui-setup.ps1").read_text(encoding="utf-8")
    assert "/win32manifest:$manifest" in build
    assert "$setupBytes -gt $maxSetupBytes" in build
    assert 'Join-Path $repoRoot "VERSION"' in build
    assert "v$version-desktop" in build
