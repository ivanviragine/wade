"""Local comparisons and file reads for the selected live checkout."""

from __future__ import annotations

import os
import stat
import time
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

from wade.git.checkout import _read
from wade.git.delivery import local_default
from wade.models.continuity import Checkout
from wade.utils.gitref import is_valid_git_ref


def fork(
    checkout: Checkout, base: str | None, visible: Callable[[str], bool]
) -> tuple[str, str] | None:
    """Use only locally available refs. Never guess another base for a known target."""
    if not checkout.head:
        return None
    root = checkout.path
    base = base or local_default(root)
    for name in (base,) if base else ("main", "master"):
        if not is_valid_git_ref(name) or not visible(name):
            continue
        for prefix in ("refs/remotes/origin/", "refs/heads/"):
            if prefix.startswith("refs/remotes/") and not visible("origin/" + name):
                continue
            tip = _read(
                root,
                "--no-replace-objects",
                "rev-parse",
                "--verify",
                "--quiet",
                f"{prefix}{name}^{{commit}}",
                optional=True,
            ).strip()
            if tip:
                common = _read(
                    root, "--no-replace-objects", "merge-base", tip, checkout.head, optional=True
                ).strip()
                return (prefix + name, common) if common else None
    return None


def renames(root: Path, *revisions: str) -> list[tuple[str, str]]:
    """Read both ends, including moves beyond the status display limit."""
    raw = _read(
        root,
        "--no-replace-objects",
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--find-renames",
        # Do not silently lose inexact moves to the repository's renameLimit.
        # Bound the work by elapsed time instead.
        "-l0",
        "--diff-filter=R",
        "--name-status",
        "-z",
        *revisions,
        "--",
        end=time.monotonic() + 10,
    )
    fields = raw.removesuffix("\0").split("\0")
    return list(zip(fields[1::3], fields[2::3], strict=True))


def files(root: Path, *, end: float) -> list[str]:
    raw = _read(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", end=end)
    return sorted(set(raw.split("\0")) - {""})


def read(root: Path, name: str, limit: int, *, offset: int = 0) -> bytes | None:
    """Open each component relative to its parent. Never follow links or wait for pipes."""
    parts = name.split("/")
    if any(p in {"", ".", ".."} for p in parts) or not hasattr(os, "O_NOFOLLOW"):
        return None
    try:
        with ExitStack() as stack:
            parent = None
            for folder in (str(root), *parts[:-1]):
                parent = os.open(
                    folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
                )
                stack.callback(os.close, parent)
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return None
            with os.fdopen(fd, "rb", closefd=False) as stream:
                if offset and b"\0" in stream.read(8192):
                    return None
                stream.seek(offset)
                data = stream.read(limit)
                return None if b"\0" in data else data
    except (OSError, NotImplementedError):
        return None
