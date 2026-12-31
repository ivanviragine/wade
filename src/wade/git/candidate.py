"""Verify the exact branch and working state associated with a delivery."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from wade.git.checkout import (
    _read,
    _read_bytes,
    checkout_locations,
    file_stamp,
    snapshot_with_git_dir,
)
from wade.git.delivery import origin_identity, remote_target
from wade.git.repo import GitError
from wade.git.worktree import create_worktree
from wade.models.continuity import Snapshot
from wade.models.run import Run
from wade.utils import safe_state
from wade.utils.gitref import is_valid_git_ref


def branch_tip(root: Path, branch: str) -> str | None:
    if not is_valid_git_ref(branch):
        raise GitError("Invalid delivery branch.")
    ref = "refs/heads/" + branch
    result = _read(root, "ls-remote", "--refs", "origin", ref)
    for line in result.splitlines():
        tip, _, name = line.partition("\t")
        if name == ref:
            return tip
    if result:
        raise GitError(f"Could not identify origin/{branch}.")
    return None


def verify_source(run: Run) -> None:
    if checkout_locations(run.root) != (run.root, run.common) or origin_identity(run.root) != (
        run.origin,
        run.repository,
    ):
        raise GitError("The checkout or origin changed. Check the delivery destination.")


def _worktree_dir(run: Run) -> Path:
    directory = Path(_read(run.checkout, "rev-parse", "--absolute-git-dir").removesuffix("\n"))
    if directory.parent != run.common / "worktrees":
        raise GitError("Expected a linked delivery worktree.")
    return directory


def owns_checkout(run: Run) -> bool:
    """Git removes the private worktree directory even when the branch survives."""
    try:
        directory = _worktree_dir(run)
    except GitError:
        return False
    return _has_marker(run, directory)


def _has_marker(run: Run, directory: Path) -> bool:
    return safe_state.read_state_file(directory, (), "checkout") == run.checkout_id.encode()


def inspect(run: Run) -> Snapshot:
    verify_source(run)
    # A linked worktree's .git file selects its private directory. Reject a
    # replacement during status collection, even if it points at the same branch.
    link = run.checkout / ".git"
    before = file_stamp(link)
    state, directory = snapshot_with_git_dir(run.checkout)
    place = state.checkout
    if (
        place.common_dir != run.common
        or place.path != run.checkout
        or place.repository != run.repository
        or place.branch != run.branch
        or not place.head
        or before is None
        or file_stamp(link) != before
        or directory.parent != run.common / "worktrees"
        or not _has_marker(run, directory)
    ):
        raise GitError("The task worktree or branch changed. Restore it before continuing.")
    return state


def fingerprint(run: Run) -> str:
    """Include the index and dirty file content, even when status paths stay the same."""
    return snapshot_fingerprint(inspect(run))


def snapshot_fingerprint(state: Snapshot) -> str:
    """Fingerprint the inspected state before any intervening operation."""
    root = state.checkout.path
    digest = hashlib.sha256(state.model_dump_json().encode())
    if state.changes:
        digest.update(_read_bytes(root, "ls-files", "-s", "-z"))
    digest.update(contents(root, state))
    return digest.hexdigest()


def contents(root: Path, state: Snapshot) -> bytes:
    """Hash the same paths across an index update, including deletions and moves."""
    digest = hashlib.sha256()
    for change in state.changes:
        path = root / change.path
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            digest.update(b"deleted")
            continue
        digest.update(str(mode).encode())
        if stat.S_ISLNK(mode):
            digest.update(os.fsencode(os.readlink(path)))
        elif stat.S_ISDIR(mode):
            # The parent repository tracks a gitlink, not nested file contents.
            if (path / ".git").exists():
                digest.update(_read_bytes(path, "rev-parse", "HEAD"))
            else:
                entry = _read_bytes(
                    root, "--literal-pathspecs", "ls-files", "--stage", "-z", "--", change.path
                )
                if not entry.startswith(b"160000 "):
                    raise GitError(f"Cannot verify changes in {change.path}. Inspect the checkout.")
                digest.update(entry)
        elif stat.S_ISREG(mode):
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
        else:
            raise GitError(f"Cannot verify changes in {change.path}. Inspect the checkout.")
    return digest.digest()


def ensure_available(run: Run) -> None:
    """Never reset, prune or replace an occupied destination."""
    verify_source(run)
    if run.checkout.exists() or run.checkout.is_symlink():
        raise GitError(f"Work already exists at {run.checkout}. Park or move it first.")
    expected = run.publication.expected if run.pr else None
    # A single-branch clone can lose the local scaffold object between sessions.
    remote = run.destination_branch
    actual = remote_target(run.root, remote)[2] if expected else branch_tip(run.root, remote)
    if remote == run.preview.target.base or actual != expected:
        if expected:
            raise GitError("The remote PR branch changed. Check the approved tip before starting.")
        raise GitError(f"Branch {run.branch} already exists on origin. Check the open PR first.")
    if _read(
        run.root, "rev-parse", "--verify", "--quiet", f"refs/heads/{run.branch}", optional=True
    ):
        raise GitError(f"Branch {run.branch} already exists. Resume or adopt its work.")


def prepare(run: Run) -> Snapshot:
    ensure_available(run)
    create_worktree(run.root, run.branch, run.checkout, run.start)
    if not safe_state.exclusive_write_state_file(
        _worktree_dir(run), (), "checkout", run.checkout_id
    ):
        raise GitError("Cannot identify the new worktree. Kept it for inspection.")
    state = inspect(run)
    if state.checkout.head != run.start or state.changes:
        raise GitError(
            "New worktree differs from the approved start. Work preserved for inspection."
        )
    return state


def ignored_stamp(checkout: Path, paths: tuple[str, ...]) -> str:
    """Detect edits and replacements without reading secrets or hashing dependencies."""
    digest = hashlib.sha256()
    for name in paths:
        info = (checkout / name).lstat()
        digest.update(str((info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)).encode())
    return digest.hexdigest()


def ignored_paths(checkout: Path) -> tuple[str, ...]:
    """Unforced worktree removal also removes ignored files. Name the affected paths."""
    output = _read(
        checkout,
        "ls-files",
        "-z",
        "--others",
        "--ignored",
        "--exclude-standard",
    )
    return tuple(filter(None, output.split("\0")))
