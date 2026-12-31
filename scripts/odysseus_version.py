"""Single source of truth for the public Odysseus version and desktop release tag."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION"
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
RELEASE_REPO = "sacor10/odysseus"

STAMP_TARGETS = (
    ROOT / "src" / "constants.py",
    ROOT / "desktop-maui" / "OdysseusDesktop" / "OdysseusDesktop.csproj",
    ROOT / "desktop-maui" / "installer" / "MauiSetup.cs",
)


def read_version(root: Path | None = None) -> str:
    path = (root or ROOT) / "VERSION"
    version = path.read_text(encoding="utf-8").strip()
    if not SEMVER.fullmatch(version):
        raise ValueError(f"VERSION must be MAJOR.MINOR.PATCH, got {version!r}")
    return version


def bump_patch(version: str) -> str:
    match = SEMVER.fullmatch(version)
    if not match:
        raise ValueError(f"VERSION must be MAJOR.MINOR.PATCH, got {version!r}")
    major, minor, patch = (int(part) for part in match.groups())
    return f"{major}.{minor}.{patch + 1}"


def release_tag(version: str) -> str:
    return f"v{version}-desktop"


def release_url(version: str, repo: str = RELEASE_REPO) -> str:
    return f"https://github.com/{repo}/releases/download/{release_tag(version)}"


def write_version(version: str, root: Path | None = None) -> None:
    if not SEMVER.fullmatch(version):
        raise ValueError(f"VERSION must be MAJOR.MINOR.PATCH, got {version!r}")
    base = root or ROOT
    (base / "VERSION").write_text(version + "\n", encoding="utf-8")
    sync_version_files(version, base)


def _replace_once(text: str, pattern: str, replacement: str, path: Path) -> str:
    updated, count = re.subn(pattern, replacement, text, count=1, flags=re.M)
    if count != 1:
        raise ValueError(f"Could not stamp version in {path}")
    return updated


def sync_version_files(version: str | None = None, root: Path | None = None) -> str:
    base = root or ROOT
    version = version or read_version(base)
    file_version = f"{version}.0"

    constants = base / "src" / "constants.py"
    constants.write_text(
        _replace_once(
            constants.read_text(encoding="utf-8"),
            r'^_APP_VERSION_FALLBACK = "[^"]+"',
            f'_APP_VERSION_FALLBACK = "{version}"',
            constants,
        ),
        encoding="utf-8",
    )

    csproj = base / "desktop-maui" / "OdysseusDesktop" / "OdysseusDesktop.csproj"
    csproj.write_text(
        _replace_once(
            csproj.read_text(encoding="utf-8"),
            r"<ApplicationDisplayVersion>[^<]+</ApplicationDisplayVersion>",
            f"<ApplicationDisplayVersion>{version}</ApplicationDisplayVersion>",
            csproj,
        ),
        encoding="utf-8",
    )

    setup = base / "desktop-maui" / "installer" / "MauiSetup.cs"
    setup_text = setup.read_text(encoding="utf-8")
    setup_text = _replace_once(
        setup_text,
        r'\[assembly: AssemblyVersion\("[^"]+"\)\]',
        f'[assembly: AssemblyVersion("{file_version}")]',
        setup,
    )
    setup_text = _replace_once(
        setup_text,
        r'\[assembly: AssemblyFileVersion\("[^"]+"\)\]',
        f'[assembly: AssemblyFileVersion("{file_version}")]',
        setup,
    )
    setup_text = _replace_once(
        setup_text,
        r'private const string AppVersion = "[^"]+";',
        f'private const string AppVersion = "{version}";',
        setup,
    )
    setup.write_text(setup_text, encoding="utf-8")
    return version


def stamped_versions(root: Path | None = None) -> dict[str, str]:
    base = root or ROOT
    constants = (base / "src" / "constants.py").read_text(encoding="utf-8")
    csproj = (base / "desktop-maui" / "OdysseusDesktop" / "OdysseusDesktop.csproj").read_text(encoding="utf-8")
    setup = (base / "desktop-maui" / "installer" / "MauiSetup.cs").read_text(encoding="utf-8")
    return {
        "VERSION": read_version(base),
        "APP_VERSION": re.search(r'^_APP_VERSION_FALLBACK = "([^"]+)"', constants, re.M).group(1),
        "ApplicationDisplayVersion": re.search(
            r"<ApplicationDisplayVersion>([^<]+)</ApplicationDisplayVersion>", csproj
        ).group(1),
        "AssemblyVersion": re.search(r'AssemblyVersion\("([^"]+)"\)', setup).group(1),
        "AssemblyFileVersion": re.search(r'AssemblyFileVersion\("([^"]+)"\)', setup).group(1),
        "AppVersion": re.search(r'private const string AppVersion = "([^"]+)";', setup).group(1),
    }


def git_tag_exists(tag: str, root: Path | None = None) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
        cwd=root or ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


def git_tag_commit(tag: str, root: Path | None = None) -> str | None:
    result = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}"],
        cwd=root or ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def git_head(root: Path | None = None) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=root or ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()
