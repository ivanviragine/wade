"""Verify the exact branch and working state associated with a delivery."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from wade.git.checkout import _read, _read_bytes, checkout_locations, origin_repository, snapshot
from wade.git.delivery import origin_fingerprint, remote_target
from wade.git.repo import GitError
from wade.git.worktree import create_worktree
from wade.models.continuity import Snapshot
from wade.models.run import Run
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
    if (
        checkout_locations(run.root) != (run.root, run.common)
        or origin_fingerprint(run.root) != run.origin
        or origin_repository(run.root) != run.repository
    ):
        raise GitError("The checkout or origin changed. Check the delivery destination.")


def inspect(run: Run) -> Snapshot:
    verify_source(run)
    state = snapshot(run.checkout)
    place = state.checkout
    if (
        place.common_dir != run.common
        or place.path != run.checkout
        or place.repository != run.repository
        or place.branch != run.branch
        or not place.head
    ):
        raise GitError("The task worktree or branch changed. Restore it before continuing.")
    return state


def fingerprint(run: Run) -> str:
    """Include the index and dirty file content, even when status paths stay the same."""
    state = inspect(run)
    digest = hashlib.sha256(state.model_dump_json().encode())
    if state.changes:
        digest.update(_read_bytes(run.checkout, "ls-files", "-s", "-z"))
    digest.update(contents(run.checkout, state))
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


def prepare(run: Run) -> None:
    ensure_available(run)
    create_worktree(run.root, run.branch, run.checkout, run.start)
    state = inspect(run)
    if state.checkout.head != run.start or state.changes:
        raise GitError(
            "New worktree differs from the approved start. Work preserved for inspection."
        )


def ignored_paths(checkout: Path) -> tuple[str, ...]:
    """Unforced worktree removal also removes ignored files. Name the affected paths."""
    output = _read(
        checkout,
        "ls-files",
        "-z",
        "--others",
        "--ignored",
        "--exclude-standard",
        "--directory",
        "--no-empty-directory",
    )
    return tuple(filter(None, output.split("\0")))
