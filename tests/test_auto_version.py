"""Public version stamps stay derived from VERSION and bump on release."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from odysseus_version import (  # noqa: E402
    bump_patch,
    read_version,
    release_tag,
    release_url,
    stamped_versions,
    sync_version_files,
    write_version,
)
from auto_version import bump_if_released, needs_push_bump  # noqa: E402


def test_auto_version_workflow_creates_draft_releases():
    workflow = (ROOT / ".github" / "workflows" / "auto-version.yml").read_text(encoding="utf-8")
    assert "gh release create" in workflow
    assert "--draft" in workflow
    assert "--latest" not in workflow


def test_repo_version_stamps_match_version_file():
    version = read_version(ROOT)
    stamps = stamped_versions(ROOT)
    assert stamps["VERSION"] == version
    assert stamps["APP_VERSION"] == version
    assert stamps["ApplicationDisplayVersion"] == version
    assert stamps["AppVersion"] == version
    assert stamps["AssemblyVersion"] == f"{version}.0"
    assert stamps["AssemblyFileVersion"] == f"{version}.0"
    assert release_tag(version) == f"v{version}-desktop"
    assert release_url(version).endswith(f"/v{version}-desktop")


def test_bump_patch_increments_only_the_patch():
    assert bump_patch("1.0.3") == "1.0.4"
    assert bump_patch("1.0.9") == "1.0.10"


def _seed_tree(tmp_path: Path, version: str = "1.0.3") -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "desktop-maui" / "OdysseusDesktop").mkdir(parents=True)
    (tmp_path / "desktop-maui" / "installer").mkdir(parents=True)
    (tmp_path / "VERSION").write_text(version + "\n", encoding="utf-8")
    (tmp_path / "src" / "constants.py").write_text(
        '_APP_VERSION_FALLBACK = "0.0.0"\n', encoding="utf-8"
    )
    (tmp_path / "desktop-maui" / "OdysseusDesktop" / "OdysseusDesktop.csproj").write_text(
        "<ApplicationDisplayVersion>0.0.0</ApplicationDisplayVersion>\n",
        encoding="utf-8",
    )
    (tmp_path / "desktop-maui" / "installer" / "MauiSetup.cs").write_text(
        "\n".join(
            [
                '[assembly: AssemblyVersion("0.0.0.0")]',
                '[assembly: AssemblyFileVersion("0.0.0.0")]',
                '    private const string AppVersion = "0.0.0";',
                "",
            ]
        ),
        encoding="utf-8",
    )
    return tmp_path


def test_sync_stamps_every_public_version_field(tmp_path):
    root = _seed_tree(tmp_path, "2.3.4")
    assert sync_version_files(root=root) == "2.3.4"
    stamps = stamped_versions(root)
    assert stamps["APP_VERSION"] == "2.3.4"
    assert stamps["ApplicationDisplayVersion"] == "2.3.4"
    assert stamps["AppVersion"] == "2.3.4"
    assert stamps["AssemblyVersion"] == "2.3.4.0"
    assert stamps["AssemblyFileVersion"] == "2.3.4.0"


def test_bump_if_released_increments_when_the_desktop_tag_exists(tmp_path):
    root = _seed_tree(tmp_path, "1.0.3")
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "tag", "v1.0.3-desktop"], cwd=root, check=True)

    assert bump_if_released(root) == "1.0.4"
    assert read_version(root) == "1.0.4"
    assert stamped_versions(root)["APP_VERSION"] == "1.0.4"


def test_bump_if_released_keeps_an_unreleased_version(tmp_path):
    root = _seed_tree(tmp_path, "1.0.4")
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=root, check=True, capture_output=True)

    assert bump_if_released(root) == "1.0.4"
    assert stamped_versions(root)["APP_VERSION"] == "1.0.4"


def test_needs_push_bump_when_head_moved_past_the_current_tag(tmp_path):
    root = _seed_tree(tmp_path, "1.0.3")
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "tag", "v1.0.3-desktop"], cwd=root, check=True)
    assert needs_push_bump(root) is False

    (root / "note.txt").write_text("later\n", encoding="utf-8")
    subprocess.run(["git", "add", "note.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "later"], cwd=root, check=True, capture_output=True)
    assert needs_push_bump(root) is True


def test_write_version_rejects_non_semver(tmp_path):
    root = _seed_tree(tmp_path)
    try:
        write_version("1.0", root)
    except ValueError as error:
        assert "MAJOR.MINOR.PATCH" in str(error)
    else:
        raise AssertionError("expected invalid version to fail")
