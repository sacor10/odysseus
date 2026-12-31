import os
import subprocess
import uuid
from pathlib import Path

import pytest


def _compile_uninstall_harness(tmp_path: Path) -> Path:
    source = Path(__file__).resolve().parents[1] / "installer" / "Uninstall.cs"
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    harness = tmp_path / "Harness.cs"
    harness.write_text(
        """
using System;
class Harness {
    static void Main(string[] args) {
        if (args[0] == "paths") {
            foreach (string path in Uninstall.GetDeletionPaths(
                @"C:\\test\\home", @"C:\\test\\logs", Boolean.Parse(args[1]), Boolean.Parse(args[2])))
                Console.WriteLine(path);
            return;
        }
        if (args[0] == "uninstall") {
            Uninstall.UninstallCore(
                args[1], args[2], args[3], args[4], args[5], args[6], args[7],
                Boolean.Parse(args[8]), Boolean.Parse(args[9]));
            return;
        }
        if (args[0] == "shortcut") {
            Type t = Type.GetTypeFromProgID("WScript.Shell");
            dynamic s = Activator.CreateInstance(t);
            dynamic lnk = s.CreateShortcut(args[1]);
            lnk.TargetPath = args[2];
            lnk.Save();
            return;
        }
        throw new ArgumentException("Unknown mode: " + args[0]);
    }
}
""",
        encoding="utf-8",
    )
    executable = tmp_path / f"harness-{uuid.uuid4().hex[:8]}.exe"
    subprocess.run(
        [
            str(compiler), "/nologo", "/target:exe", "/main:Harness", f"/out:{executable}",
            "/reference:System.Windows.Forms.dll", "/reference:Microsoft.CSharp.dll",
            str(source), str(harness),
        ],
        check=True, capture_output=True, text=True,
    )
    return executable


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


@pytest.mark.skipif(os.name != "nt", reason="Uses the Windows .NET Framework compiler")
@pytest.mark.parametrize(
    ("delete_data", "delete_models", "expected"),
    [
        (False, False, []),
        (True, False, [r"C:\test\home\data", r"C:\test\logs"]),
        (False, True, [r"C:\test\home\models", r"C:\test\home\runtime"]),
        (True, True, [r"C:\test\home\data", r"C:\test\logs",
                      r"C:\test\home\models", r"C:\test\home\runtime"]),
    ],
)
def test_uninstall_choices_select_only_requested_folders(tmp_path, delete_data, delete_models, expected):
    executable = _compile_uninstall_harness(tmp_path)
    result = subprocess.run(
        [str(executable), "paths", str(delete_data), str(delete_models)],
        check=True, capture_output=True, text=True,
    )
    assert result.stdout.splitlines() == expected


@pytest.mark.skipif(os.name != "nt", reason="Uses the Windows .NET Framework compiler and registry")
@pytest.mark.parametrize(
    ("delete_data", "delete_models"),
    [(False, False), (True, False), (False, True), (True, True)],
)
def test_uninstall_core_respects_data_model_choices_and_shortcuts(tmp_path, delete_data, delete_models):
    import winreg

    reg_key = rf"Software\OdysseusTest\{uuid.uuid4().hex}"
    install_dir = tmp_path / "install"
    home = tmp_path / "home"
    local_data = tmp_path / "local"
    programs_dir = tmp_path / "programs"
    desktop_dir = tmp_path / "desktop"
    external_dir = tmp_path / "external"
    for folder in (
        install_dir, home / "data", home / "models", home / "runtime",
        local_data / "logs", programs_dir, desktop_dir, external_dir,
    ):
        folder.mkdir(parents=True)
    exe = install_dir / "Odysseus.exe"
    exe.write_bytes(b"app")
    (home / "data" / "app.db").write_bytes(b"db")
    (local_data / "logs" / "app.log").write_bytes(b"log")
    (home / "models" / "managed.gguf").write_bytes(b"model")
    (home / "runtime" / "llama-server.exe").write_bytes(b"rt")
    external_model = external_dir / "imported.gguf"
    external_model.write_bytes(b"keep")
    unrelated_exe = external_dir / "unrelated.exe"
    unrelated_exe.write_bytes(b"other")

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_key) as key:
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir) + "\\")

    build_dir = tmp_path / "build"
    build_dir.mkdir()
    try:
        harness = _compile_uninstall_harness(build_dir)
        subprocess.run([str(harness), "shortcut", str(programs_dir / "Odysseus.lnk"), str(exe)], check=True)
        subprocess.run([str(harness), "shortcut", str(desktop_dir / "Odysseus.lnk"), str(unrelated_exe)], check=True)

        subprocess.run(
            [
                str(harness), "uninstall", str(install_dir), str(exe), str(home),
                str(local_data), reg_key, str(programs_dir), str(desktop_dir),
                str(delete_data), str(delete_models),
            ],
            check=True, capture_output=True, text=True,
        )
        assert not exe.exists()
        assert not (programs_dir / "Odysseus.lnk").exists()
        assert (desktop_dir / "Odysseus.lnk").exists()
        assert external_model.read_bytes() == b"keep"
        assert (home / "data").exists() is (not delete_data)
        assert (local_data / "logs").exists() is (not delete_data)
        assert (home / "models").exists() is (not delete_models)
        assert (home / "runtime").exists() is (not delete_models)
        with pytest.raises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_key)
    finally:
        _delete_test_reg_key(reg_key)


@pytest.mark.skipif(os.name != "nt", reason="Uses Windows NTFS junctions and .NET Framework compiler")
def test_uninstall_core_refuses_reparse_point_in_data(tmp_path):
    reg_key = rf"Software\OdysseusTest\{uuid.uuid4().hex}"
    install_dir = tmp_path / "install"
    home = tmp_path / "home"
    local_data = tmp_path / "local"
    programs_dir = tmp_path / "programs"
    desktop_dir = tmp_path / "desktop"
    target_dir = tmp_path / "target"
    for folder in (install_dir, home / "data", local_data / "logs", programs_dir, desktop_dir, target_dir):
        folder.mkdir(parents=True)
    exe = install_dir / "Odysseus.exe"
    exe.write_bytes(b"app")
    sentinel = target_dir / "sentinel.txt"
    sentinel.write_text("safe", encoding="utf-8")
    junction = home / "data" / "linked"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target_dir)], check=True, capture_output=True)

    build_dir = tmp_path / "build"
    build_dir.mkdir()
    try:
        harness = _compile_uninstall_harness(build_dir)
        result = subprocess.run(
            [
                str(harness), "uninstall", str(install_dir), str(exe), str(home),
                str(local_data), reg_key, str(programs_dir), str(desktop_dir),
                "true", "false",
            ],
            capture_output=True, text=True,
        )
        assert result.returncode != 0
        assert "link" in (result.stdout + result.stderr).lower()
        assert sentinel.read_text(encoding="utf-8") == "safe"
        assert exe.exists()
    finally:
        if junction.exists():
            subprocess.run(["cmd", "/c", "rmdir", str(junction)], capture_output=True)
        _delete_test_reg_key(reg_key)
