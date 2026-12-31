"""Bump, sync, and report the Odysseus public version."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from odysseus_version import (
    ROOT,
    bump_patch,
    git_head,
    git_tag_commit,
    git_tag_exists,
    read_version,
    release_tag,
    sync_version_files,
    write_version,
)


def current_release_is_published(root: Path = ROOT) -> bool:
    return git_tag_exists(release_tag(read_version(root)), root)


def bump_if_released(root: Path = ROOT) -> str:
    version = read_version(root)
    if current_release_is_published(root):
        version = bump_patch(version)
        write_version(version, root)
    else:
        sync_version_files(version, root)
    return version


def bump(root: Path = ROOT) -> str:
    version = bump_patch(read_version(root))
    write_version(version, root)
    return version


def needs_push_bump(root: Path = ROOT) -> bool:
    """Return True when main moved past the tag for the current VERSION."""
    tag = release_tag(read_version(root))
    tagged = git_tag_commit(tag, root)
    return tagged is not None and tagged != git_head(root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--print", action="store_true", help="Print the current VERSION")
    action.add_argument("--sync", action="store_true", help="Stamp VERSION into the app and installer")
    action.add_argument("--bump", action="store_true", help="Increment PATCH and stamp the new version")
    action.add_argument(
        "--bump-if-released",
        action="store_true",
        help="Bump PATCH only when the current desktop tag already exists",
    )
    action.add_argument(
        "--needs-push-bump",
        action="store_true",
        help="Exit 0 when a push should bump because HEAD moved past the current tag",
    )
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    root = args.root.resolve()

    if args.print:
        print(read_version(root))
        return 0
    if args.sync:
        print(sync_version_files(root=root))
        return 0
    if args.bump:
        print(bump(root))
        return 0
    if args.bump_if_released:
        print(bump_if_released(root))
        return 0
    if needs_push_bump(root):
        print("yes")
        return 0
    print("no")
    return 1


if __name__ == "__main__":
    sys.exit(main())
