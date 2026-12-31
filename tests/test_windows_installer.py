import os
import subprocess
import uuid
from pathlib import Path

import pytest


def _compile_setup_harness(tmp_path: Path, payload_bytes: bytes, uninstaller_bytes: bytes) -> Path:
    source = Path(__file__).resolve().parents[1] / "installer" / "Setup.cs"
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    payload = tmp_path / "payload.bin"
    uninstaller = tmp_path / "uninstall.bin"
    payload.write_bytes(payload_bytes)
    uninstaller.write_bytes(uninstaller_bytes)
    harness = tmp_path / "SetupHarness.cs"
    harness.write_text(
        """
using System;
using System.IO;
using System.Windows.Forms;
class SetupHarness {
    static int Main(string[] args) {
        string mode = args[0];
        if (mode == "install") {
            bool ok = Setup.InstallCore(args[1], args[2], args[3], args[4], Boolean.Parse(args[5]), delegate(string p) { return false; });
            Console.WriteLine(ok ? "INSTALLED" : "CANCELLED");
            return 0;
        }
        if (mode == "freespace") {
            try {
                Setup.EnsureFreeSpace(args[1], Int64.Parse(args[2]));
                Console.WriteLine("OK");
                return 0;
            } catch (IOException ex) {
                Console.WriteLine("IOERROR:" + ex.Message);
                return 2;
            }
        }
        if (mode == "shortcut") {
            Type t = Type.GetTypeFromProgID("WScript.Shell");
            dynamic s = Activator.CreateInstance(t);
            dynamic lnk = s.CreateShortcut(args[1]);
            lnk.TargetPath = args[2];
            lnk.Save();
            return 0;
        }
        if (mode == "readshortcut") {
            Type t = Type.GetTypeFromProgID("WScript.Shell");
            dynamic s = Activator.CreateInstance(t);
            dynamic lnk = s.CreateShortcut(args[1]);
            Console.WriteLine(Convert.ToString(lnk.TargetPath));
            return 0;
        }
        return 1;
    }
}
""",
        encoding="utf-8",
    )
    exe = tmp_path / f"setup-harness-{uuid.uuid4().hex[:8]}.exe"
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:exe",
            "/main:SetupHarness",
            f"/out:{exe}",
            f"/resource:{payload},OdysseusPayload",
            f"/resource:{uninstaller},OdysseusUninstaller",
            "/reference:System.Windows.Forms.dll",
            "/reference:System.Drawing.dll",
            "/reference:Microsoft.CSharp.dll",
            str(source),
            str(harness),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return exe


def _delete_test_reg_key(subkey: str) -> None:
    import winreg

    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
    except FileNotFoundError:
        pass
    parent = subkey.rsplit("\\", 1)[0]
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, parent)
    except OSError:
        pass


@pytest.mark.skipif(os.name != "nt", reason="Uses the Windows .NET Framework compiler and registry")
def test_setup_install_repair_and_conflict_lifecycle(tmp_path):
    import winreg

    reg_key = rf"Software\OdysseusTest\{uuid.uuid4().hex}"
    install_dir = tmp_path / "app"
    other_dir = tmp_path / "other"
    programs_dir = tmp_path / "programs"
    desktop_dir = tmp_path / "desktop"
    programs_dir.mkdir()
    desktop_dir.mkdir()
    user_note = install_dir / "keep-me.txt"

    try:
        v1_dir = tmp_path / "v1"
        v1_dir.mkdir()
        v1 = _compile_setup_harness(v1_dir, b"app-v1", b"uninst-v1")
        res = subprocess.run(
            [str(v1), "install", str(install_dir), reg_key, str(programs_dir), str(desktop_dir), "true"],
            check=True, capture_output=True, text=True,
        )
        assert res.stdout.strip() == "INSTALLED"
        assert (install_dir / "Odysseus.exe").read_bytes() == b"app-v1"
        assert (install_dir / "Uninstall.exe").read_bytes() == b"uninst-v1"
        assert (programs_dir / "Odysseus.lnk").is_file()
        assert (desktop_dir / "Odysseus.lnk").is_file()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_key) as key:
            assert winreg.QueryValueEx(key, "InstallLocation")[0] == str(install_dir)
            assert winreg.QueryValueEx(key, "DisplayName")[0] == "Odysseus"

        # Repair install with a trailing backslash preserves unrelated files and updates payload.
        user_note.write_text("do not delete", encoding="utf-8")
        v2_dir = tmp_path / "v2"
        v2_dir.mkdir()
        v2 = _compile_setup_harness(v2_dir, b"app-v2", b"uninst-v2")
        res = subprocess.run(
            [str(v2), "install", str(install_dir) + "\\", reg_key, str(programs_dir), str(desktop_dir), "false"],
            check=True, capture_output=True, text=True,
        )
        assert res.stdout.strip() == "INSTALLED"
        assert (install_dir / "Odysseus.exe").read_bytes() == b"app-v2"
        assert (install_dir / "Uninstall.exe").read_bytes() == b"uninst-v2"
        assert user_note.read_text(encoding="utf-8") == "do not delete"

        # Installing to a different folder while already installed is rejected.
        conflict = subprocess.run(
            [str(v2), "install", str(other_dir), reg_key, str(programs_dir), str(desktop_dir), "false"],
            capture_output=True, text=True,
        )
        assert conflict.returncode != 0
        assert "already installed" in (conflict.stdout + conflict.stderr)
        assert not (other_dir / "Odysseus.exe").exists()
    finally:
        _delete_test_reg_key(reg_key)


@pytest.mark.skipif(os.name != "nt", reason="Uses the Windows .NET Framework compiler and registry")
def test_setup_refuses_unrelated_shortcut_and_insufficient_disk_space(tmp_path):
    reg_key = rf"Software\OdysseusTest\{uuid.uuid4().hex}"
    install_dir = tmp_path / "app"
    programs_dir = tmp_path / "programs"
    desktop_dir = tmp_path / "desktop"
    programs_dir.mkdir()
    desktop_dir.mkdir()
    build_dir = tmp_path / "build"
    build_dir.mkdir()

    try:
        harness = _compile_setup_harness(build_dir, b"app", b"uninst")
        unrelated = tmp_path / "other.exe"
        unrelated.write_bytes(b"other")
        subprocess.run(
            [str(harness), "shortcut", str(programs_dir / "Odysseus.lnk"), str(unrelated)],
            check=True,
        )
        shortcut_conflict = subprocess.run(
            [str(harness), "install", str(install_dir), reg_key, str(programs_dir), str(desktop_dir), "false"],
            capture_output=True, text=True,
        )
        assert shortcut_conflict.returncode != 0
        assert "unrelated shortcut" in (shortcut_conflict.stdout + shortcut_conflict.stderr)
        assert not (install_dir / "Odysseus.exe").exists()

        no_space = subprocess.run(
            [str(harness), "freespace", str(install_dir), str(10**16)],
            capture_output=True, text=True,
        )
        assert no_space.returncode == 2
        assert "disk space" in no_space.stdout
    finally:
        _delete_test_reg_key(reg_key)
