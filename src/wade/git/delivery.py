"""Read delivery settings from pinned Git objects, independent of the writer's tree."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from wade.git.checkout import _read, _read_bytes, origin_urls, repository_from_urls
from wade.git.repo import GitError
from wade.utils.gitref import is_valid_git_ref


class MissingBaseError(GitError):
    """The chosen branch is not on origin. The message carries no output from Git."""


def changed_paths(root: Path, before: str, after: str) -> str:
    """Show the files that differ between two selected commits."""
    if before == after:
        return ""
    return _read(root, "diff", "--name-status", before, after, "--").strip()


def origin_fingerprint(root: Path) -> str:
    return hashlib.sha256(origin_urls(root).encode()).hexdigest()


def origin_identity(root: Path) -> tuple[str, str | None]:
    """Bind the exact fingerprint and normalized identity to one fresh config read."""
    urls = origin_urls(root)
    return hashlib.sha256(urls.encode()).hexdigest(), repository_from_urls(urls)


def local_default(root: Path) -> str | None:
    """A hint for setup. Delivery always discovers the live remote default."""
    ref = _read(root, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", optional=True).strip()
    if ref.startswith("refs/remotes/origin/"):
        return ref.removeprefix("refs/remotes/origin/")
    return None


def primary_tip(root: Path) -> str | None:
    return _read(root, "rev-parse", "--verify", "--quiet", "HEAD", optional=True).strip() or None


def project_file(root: Path, revision: str) -> bytes | None:
    """Missing is different from a failed read, a directory or a symlink."""
    return committed_file(root, revision, ".wade.yml")


def committed_file(
    root: Path, revision: str, path: str, *, max_bytes: int | None = None
) -> bytes | None:
    """Read one regular blob by exact repository path, ignoring local replacements."""
    entry = _read(root, "--no-replace-objects", "ls-tree", revision, "--", ":(literal)" + path)
    if not entry:
        return None
    if not entry.startswith(("100644 blob ", "100755 blob ")):
        raise GitError(f"{path} must be a regular file in the selected commit.")
    blob = entry.split()[2]
    if max_bytes is not None:
        size = int(_read(root, "--no-replace-objects", "cat-file", "-s", blob))
        if size > max_bytes:
            raise ValueError("Document exceeds the available space.")
    return _read_bytes(root, "--no-replace-objects", "cat-file", "blob", blob)


def tracked_tip(root: Path, base: str) -> str:
    """Read a cached origin branch without fetching or trusting the working branch."""
    if not is_valid_git_ref(base):
        raise GitError("Invalid base branch.")
    return _read(
        root,
        "--no-replace-objects",
        "rev-parse",
        "--verify",
        f"refs/remotes/origin/{base}^{{commit}}",
    ).strip()


def remote_target(root: Path, requested: str | None) -> tuple[str, str, str]:
    """Return default branch, selected branch and the exact advertised commit."""
    if requested is not None and not is_valid_git_ref(requested):
        raise GitError("Invalid base branch. Use --base with a plain remote branch name.")
    refs = [f"refs/heads/{requested}"] if requested else []
    response = _read(root, "ls-remote", "--symref", "origin", "HEAD", *refs)
    default = head = selected = ""
    for line in response.splitlines():
        value, _, ref = line.partition("\t")
        if ref == "HEAD" and value.startswith("ref: refs/heads/"):
            default = value.removeprefix("ref: refs/heads/")
        elif ref == "HEAD":
            head = value
        elif requested and ref == refs[0]:
            selected = value
    if not is_valid_git_ref(default):
        raise GitError("Cannot verify the default branch on origin. Check origin's HEAD.")
    base = requested or default
    revision = head if base == default else selected
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision):
        raise MissingBaseError(f"Cannot find {base!r} on origin. Push it first or correct --base.")
    if not _read(root, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}", optional=True):
        # Ask for the branch by name. Some servers refuse a raw object request.
        # An empty refmap leaves the developer's tracking branches untouched.
        # Older Git versions always record the most recent fetch in FETCH_HEAD.
        version = re.search(r"(\d+)\.(\d+)", _read(root, "version"))
        silent = (
            ["--no-write-fetch-head"]
            if version and tuple(map(int, version.groups())) >= (2, 29)
            else []
        )
        _read(
            root,
            "fetch",
            *silent,
            "--no-tags",
            "--no-prune",
            "--refmap=",
            "--no-recurse-submodules",
            "origin",
            f"refs/heads/{base}",
        )
        if not _read(
            root, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}", optional=True
        ):
            raise GitError(
                f"Could not fetch the advertised commit on {base!r}. Refresh the preview."
            )
    return default, base, revision
