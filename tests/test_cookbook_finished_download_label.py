from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1] / "static/js/cookbookRunning.js"


def test_completed_downloads_use_the_finished_ui_label():
    source = SOURCE.read_text(encoding="utf-8")

    assert "status === 'done' || status === 'completed'" in source
    assert "if (_isFinishedDownload(status, type)) return 'finished';" in source
    assert "_isFinishedDownload(task.status, task.type)" in source
    assert "uptime.style.display = 'none'" in source
    assert "clearInterval(el._uptimeInterval)" in source


def test_windows_log_follow_command_exits_after_download_markers():
    source = SOURCE.read_text(encoding="utf-8")
    assert "function _windowsLogFollowCmd(task)" in source
    assert "Get-Content $log -Wait" in source
    assert "DOWNLOAD_OK|DOWNLOAD_FAILED|=== Process exited with code" in source
    assert "powershell -NoProfile -Command '${ps}'" in source
    assert "-Wait\\\"\"" not in source
