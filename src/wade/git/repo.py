"""Repo introspection via subprocess — is_git_repo, branches, clean checks."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import structlog

log = structlog.get_logger(__name__)


# Repository-specific state from `git rev-parse --local-env-vars`. Keep
# user/system configuration, transport helpers and other process settings.
_LOCAL_ENV = frozenset(
    "GIT_" + name
    for name in (
        "ALTERNATE_OBJECT_DIRECTORIES",
        "CONFIG",
        "CONFIG_PARAMETERS",
        "CONFIG_COUNT",
        "OBJECT_DIRECTORY",
        "DIR",
        "WORK_TREE",
        "IMPLICIT_WORK_TREE",
        "GRAFT_FILE",
        "INDEX_FILE",
        "NO_REPLACE_OBJECTS",
        "REPLACE_REF_BASE",
        "PREFIX",
        "SHALLOW_FILE",
        "COMMON_DIR",
    )
)


def git_environment() -> dict[str, str]:
    """Select the given checkout even when Git launched the caller from another repo."""
    return {k: v for k, v in os.environ.items() if k not in _LOCAL_ENV}


class GitError(Exception):
    """Raised when a git command fails unexpectedly."""


def _run_git(
    *args: str,
    cwd: Path,
    check: bool = True,
    input_text: str | None = None,
    errors: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a git command and return the CompletedProcess result.

    Args:
        *args: Git subcommand and arguments (e.g., "rev-parse", "--git-dir").
        cwd: Working directory for the command.
        check: If True, raise GitError on non-zero exit.
        errors: How to decode output that is not UTF-8, such as an older source file.

    Returns:
        CompletedProcess with captured stdout/stderr.

    Raises:
        GitError: If check is True and the command fails.
    """
    cmd = ["git", *args]
    log.debug("git.run", cmd=cmd, cwd=str(cwd))
    try:
        result = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            errors=errors,
            check=check,
            env=git_environment(),
            input=input_text,
        )
    except subprocess.CalledProcessError as exc:
        raise GitError(
            f"git {' '.join(args)} failed (exit {exc.returncode}): {exc.stderr.strip()}"
        ) from exc
    except FileNotFoundError:
        if check:
            raise GitError(f"git {' '.join(args)} failed: git or cwd not found") from None
        # When check=False, return a synthetic failed result (matching callers'
        # expectations of a non-zero returncode rather than an exception).
        return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr="")
    return result


_LOCK_PATTERNS = (
    "index.lock",
    "Unable to create",
    "lock on reference",
    "cannot lock ref",
    ".lock': File exists",
    ".lock' failed",
    # `git stash push` reports this (not the index.lock message) when the shared
    # index lock is held by another worktree/process.
    "could not write index",
)
"""Stderr substrings that indicate a transient git lock contention.

Covers both the index lock (``index.lock``) and ref locks (``cannot lock ref``,
``Unable to create '.../refs/....lock'``) that N parallel ``wade implement``
sessions contend on during startup catchup (C3).
"""


def _run_git_with_retry(
    *args: str,
    cwd: Path,
    check: bool = True,
    retries: int = 3,
    base_delay: float = 0.3,
    probe_index_lock: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run a git command with retries on transient lock errors.

    Uses exponential backoff: *base_delay*, *base_delay * 2*, *base_delay * 4*, etc.
    Only retries when stderr matches known lock-contention patterns; all other
    errors are raised (check=True) or returned (check=False) immediately.

    Works for both ``check=True`` callers (a lock raises ``GitError`` which is
    caught and retried) and ``check=False`` callers such as ``merge``/``stash``
    (a lock yields a non-zero result whose stderr is inspected and retried).

    ``probe_index_lock`` (check=False callers only) also retries when
    :func:`_index_lock_present` reports a held index lock, even if stderr is
    empty. ``git stash push`` on older git (verified 2.43.0) exits non-zero with
    empty stdout AND stderr under a held ``index.lock``, so stderr matching alone
    misses the contention there; the direct probe is version-independent. The
    probe runs only after a command has already failed, so it adds no cost to the
    success path and leaves every other caller's behavior unchanged.
    """
    if retries < 1:
        raise ValueError("retries must be at least 1")
    for attempt in range(retries):
        try:
            result = _run_git(*args, cwd=cwd, check=check)
        except GitError as exc:
            # Only back off + retry while attempts remain; on the final attempt
            # re-raise the lock error immediately instead of paying one last
            # (wasted) backoff sleep — matching the check=False guard below.
            if attempt < retries - 1 and any(p in str(exc) for p in _LOCK_PATTERNS):
                _sleep_lock_backoff(attempt, base_delay, args)
                continue
            raise
        # check=False path: a lock surfaces as a non-zero result, not a raise.
        if (
            result.returncode != 0
            and attempt < retries - 1
            and (
                any(p in result.stderr for p in _LOCK_PATTERNS)
                or (probe_index_lock and _index_lock_present(cwd))
            )
        ):
            _sleep_lock_backoff(attempt, base_delay, args)
            continue
        return result
    # Unreachable: every loop iteration either returns result or re-raises GitError
    raise RuntimeError("Unreachable _run_git_with_retry termination")


def _sleep_lock_backoff(attempt: int, base_delay: float, args: tuple[str, ...]) -> None:
    """Sleep with exponential backoff between git lock-contention retries."""
    delay = base_delay * (2**attempt)
    log.debug("git.retry", attempt=attempt + 1, delay=delay, cmd=["git", *args])
    time.sleep(delay)


def _index_lock_present(cwd: Path) -> bool:
    """True if an index.lock for *cwd*'s index is currently held.

    ``git stash push`` on older git (verified 2.43.0) fails silently — empty
    stdout AND stderr — when the index is locked, so there is no stderr for
    ``_LOCK_PATTERNS`` to match. Probing the lock file is version-independent.

    The index a ``stash push`` locks is the *current worktree's* index, whose
    lock lives in the worktree-private git dir (``--git-dir``), not
    ``$GIT_COMMON_DIR``. In the main checkout the two coincide; in a linked
    worktree they do not, so we check both. Paths from git may be relative to
    *cwd* and are resolved here.

    Not airtight: the competing process could release the lock between the
    failed command and this probe, missing a retry. That window is symmetric
    with the pre-existing stderr-matching path (which checks slightly earlier),
    so it is not a new risk — just a known, benign gap.
    """
    for getter in (get_git_dir, get_git_common_dir):
        raw = getter(cwd)
        if not raw:
            continue
        d = Path(raw)
        if not d.is_absolute():
            d = (cwd / d).resolve()
        if (d / "index.lock").exists():
            return True
    return False


def is_git_repo(path: Path) -> bool:
    """Check whether *path* is inside a git repository.

    Args:
        path: Directory to check.

    Returns:
        True if the path is inside a git repository.
    """
    result = _run_git("rev-parse", "--git-dir", cwd=path, check=False)
    return result.returncode == 0


def is_worktree(path: Path) -> bool:
    """Check whether *path* is inside a git worktree (not the main checkout).

    A linked worktree has a .git *file* (not directory) that points to the
    main repository's worktrees directory.

    Args:
        path: Directory to check.

    Returns:
        True if the path is inside a linked worktree.
    """
    result = _run_git("rev-parse", "--git-common-dir", cwd=path, check=False)
    if result.returncode != 0:
        return False
    common_dir = result.stdout.strip()

    result2 = _run_git("rev-parse", "--git-dir", cwd=path, check=False)
    if result2.returncode != 0:
        return False
    git_dir = result2.stdout.strip()

    # In the main checkout, --git-dir and --git-common-dir resolve to the same
    # directory.  In a linked worktree they differ.
    return Path(common_dir).resolve() != Path(git_dir).resolve()


def get_main_worktree_path(path: Path) -> Path | None:
    """Return the main worktree path if path is inside a linked worktree.

    Returns None if path is already the main checkout or not a git repo.
    """
    if not is_worktree(path):
        return None
    try:
        result = _run_git("worktree", "list", "--porcelain", cwd=path)
    except GitError:
        return None
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            return Path(line[len("worktree ") :])
    return None


def get_repo_root(path: Path) -> Path:
    """Return the repository root (top-level working directory).

    This is the toplevel of *wherever you are*: inside a linked worktree it
    returns that worktree's root, NOT the main checkout. For operations that
    must act on the main checkout (pulling main, deleting branches, pruning
    worktrees, ``gh pr merge`` bookkeeping) use :func:`main_checkout_root`.

    Args:
        path: Any directory inside the repo.

    Returns:
        Absolute path to the repo root.

    Raises:
        GitError: If *path* is not inside a git repository.
    """
    result = _run_git("rev-parse", "--show-toplevel", cwd=path)
    return Path(result.stdout.strip())


def main_checkout_root(path: Path) -> Path:
    """Return the root of the *main* checkout for the repo containing *path*.

    Unlike :func:`get_repo_root` — which returns the toplevel of wherever you
    are, so a linked worktree returns its own root — this always resolves the
    main working tree. When *path* is inside a linked worktree this is the main
    worktree's path; otherwise (already the main checkout, or a non-worktree
    repo) it is *path* itself.

    Main-checkout operations must route through this so "toplevel of wherever I
    am" is never mistaken for "the main checkout": pulling main after a merge,
    ``gh pr merge --delete-branch`` bookkeeping, branch deletion, and worktree
    pruning all target the main checkout, and running them against a linked
    worktree root corrupts state or fails outright.

    Args:
        path: A repo root (typically the value from :func:`get_repo_root`).

    Returns:
        Absolute path to the main checkout root.
    """
    main = get_main_worktree_path(path)
    if main is not None:
        return main
    # Not a linked worktree (or detection failed) — *path* is already the main
    # checkout root, so fall back to it directly (no extra git call needed).
    return path


def get_current_branch(path: Path) -> str:
    """Return the name of the currently checked-out branch.

    Args:
        path: Any directory inside the repo.

    Returns:
        Branch name (e.g., "main", "feat/42-add-auth").

    Raises:
        GitError: If HEAD is detached or not in a repo.
    """
    result = _run_git("rev-parse", "--abbrev-ref", "HEAD", cwd=path)
    branch = result.stdout.strip()
    if branch == "HEAD":
        raise GitError("HEAD is detached — not on any branch")
    return branch


def get_current_branch_ref(path: Path) -> str:
    """Read HEAD's fully qualified local branch, without tag abbreviation."""
    result = _run_git("symbolic-ref", "--quiet", "HEAD", cwd=path)
    ref = result.stdout.strip()
    if not ref.startswith("refs/heads/"):
        raise GitError("HEAD does not name a local branch")
    return ref


def is_head_attached(path: Path) -> bool:
    """Check whether HEAD is attached to a branch (i.e. not detached).

    Uses ``git symbolic-ref -q HEAD``: returncode 0 means HEAD points at a
    branch ref (attached); non-zero means a detached HEAD (or not a repo).

    Args:
        path: Any directory inside the repo.

    Returns:
        True if HEAD is on a branch, False if detached or on failure.
    """
    result = _run_git("symbolic-ref", "-q", "HEAD", cwd=path, check=False)
    return result.returncode == 0


def detect_main_branch(path: Path) -> str:
    """Detect the main branch name — checks for 'main' then 'master'.

    Args:
        path: Any directory inside the repo.

    Returns:
        "main" or "master".

    Raises:
        GitError: If neither main nor master branch exists.
    """
    for candidate in ("main", "master"):
        result = _run_git(
            "rev-parse",
            "--verify",
            f"refs/heads/{candidate}",
            cwd=path,
            check=False,
        )
        if result.returncode == 0:
            log.debug("git.detect_main_branch", branch=candidate)
            return candidate
    raise GitError("Neither 'main' nor 'master' branch found")


def is_clean(path: Path) -> bool:
    """Check whether the working tree has no uncommitted changes.

    This checks both the index (staged) and the working tree (unstaged).

    Args:
        path: Any directory inside the repo.

    Returns:
        True if the working tree is clean.
    """
    result = _run_git("status", "--porcelain", cwd=path)
    return result.stdout.strip() == ""


def has_tracked_changes(path: Path) -> bool:
    """Return True when the worktree has uncommitted changes to *tracked* files.

    Ignores untracked files (``--untracked-files=no``): a freshly bootstrapped scaffold
    worktree is full of untracked output (``.wade/``, ``PLAN.md``, installed skills) that
    must not count as "dirty". Used to decide whether a checked-out scaffold branch can
    pass the tracked-edit prerequisite for a base retarget (#376 review).
    The guarded hard reset separately checks untracked/ignored collisions.

    Args:
        path: Any directory inside the repo/worktree.

    Returns:
        True if any tracked file is staged or modified.
    """
    result = _run_git("status", "--porcelain", "--untracked-files=no", cwd=path)
    return result.stdout.strip() != ""


def get_remote_url(path: Path) -> str | None:
    """Return the URL of the 'origin' remote, or None if not configured.

    Args:
        path: Any directory inside the repo.

    Returns:
        Remote URL string, or None.
    """
    result = _run_git("remote", "get-url", "origin", cwd=path, check=False)
    if result.returncode != 0:
        return None
    url = result.stdout.strip()
    return url if url else None


def get_git_dir(path: Path) -> str | None:
    """Return the git directory for *path*, or None on failure.

    Args:
        path: Any directory inside the repo.

    Returns:
        The git directory path string, or None if not in a repo.
    """
    result = _run_git("rev-parse", "--git-dir", cwd=path, check=False)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def get_dirty_status(path: Path) -> dict[str, int]:
    """Get detailed dirty working tree status.

    Returns a dict with counts for staged, unstaged, and untracked files.

    Uses ``--untracked-files=all`` so an untracked directory contributes one
    count per file inside it, matching ``get_dirty_file_paths()`` — otherwise
    a directory collapses to a single line here while the file list expands
    it, producing a summary count that disagrees with the listed files (e.g.
    "1 untracked" next to 3 listed files) in the same confirmation prompt.
    """
    result = _run_git("status", "--porcelain", "--untracked-files=all", cwd=path)
    staged = 0
    unstaged = 0
    untracked = 0
    for line in result.stdout.splitlines():
        if not line or len(line) < 2:
            continue
        index_status = line[0]
        worktree_status = line[1]
        if index_status == "?":
            untracked += 1
        else:
            if index_status not in (" ", "?"):
                staged += 1
            if worktree_status not in (" ", "?"):
                unstaged += 1
    return {"staged": staged, "unstaged": unstaged, "untracked": untracked}


def get_dirty_file_paths(cwd: Path) -> list[str]:
    """Return file paths from ``git status --porcelain --untracked-files=all``.

    ``--untracked-files=all`` forces git to list every file inside an untracked
    directory individually instead of collapsing it to a single ``dir/`` line —
    callers classify dirty paths file-by-file (e.g. wade session artifacts vs.
    genuine user changes) and a collapsed directory defeats that.
    Handles renames (``old -> new``) and quoted paths.
    Returns an empty list on failure (git not available, not a repo, etc.).
    """
    result = _run_git("status", "--porcelain", "--untracked-files=all", cwd=cwd, check=False)
    if result.returncode != 0:
        return []
    paths: list[str] = []
    for line in result.stdout.splitlines():
        if not line or len(line) < 4:
            continue
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if path.startswith('"') and path.endswith('"'):
            path = path[1:-1]
        paths.append(path)
    return paths


def list_tracked_files(cwd: Path) -> list[str]:
    """Return all tracked file paths from the git index.

    Returns an empty list on failure.
    """
    result = _run_git("ls-files", "--cached", cwd=cwd, check=False)
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def is_file_tracked(cwd: Path, filename: str) -> bool:
    """Return True if *filename* is tracked in the git index."""
    result = _run_git("ls-files", "--error-unmatch", filename, cwd=cwd, check=False)
    return result.returncode == 0


def skip_worktree_file(cwd: Path, filename: str) -> None:
    """Mark a tracked file with ``--skip-worktree`` to hide local changes from git status."""
    _run_git("update-index", "--skip-worktree", filename, cwd=cwd, check=False)


def unskip_worktree_file(cwd: Path, filename: str) -> None:
    """Remove ``--skip-worktree`` from a file to restore visibility in git status."""
    _run_git("update-index", "--no-skip-worktree", filename, cwd=cwd, check=False)


def show_file_at_ref(cwd: Path, ref: str, relpath: str) -> str | None:
    """Return the ``<ref>:<relpath>`` blob content, or None if absent.

    None covers a path missing at that ref (or a git failure) — the caller treats
    that as "no such version".
    """
    result = _run_git("show", f"{ref}:{relpath}", cwd=cwd, check=False)
    if result.returncode != 0:
        return None
    return result.stdout


def show_file_at_head(cwd: Path, relpath: str) -> str | None:
    """Return the committed ``HEAD:<relpath>`` blob content, or None if absent.

    None covers an untracked/uncommitted path (or a git failure) — the caller
    treats that as "no committed version".
    """
    return show_file_at_ref(cwd, "HEAD", relpath)


def path_exists_at_head(cwd: Path, relpath: str) -> bool | None:
    """Whether ``HEAD`` contains *relpath* — ``None`` when git cannot answer.

    :func:`show_file_at_head` deliberately collapses "absent at HEAD" and "git
    failed" into ``None``. A caller that decides whether to *delete* or
    *restore* a file cannot treat those the same: a transient git failure would
    look like "there was never a committed version". ``ls-tree`` separates them
    — exit 0 with empty output means genuinely absent, a non-zero exit means
    the state is unresolvable.
    """
    result = _run_git("ls-tree", "--name-only", "HEAD", "--", relpath, cwd=cwd, check=False)
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def checkout_paths(cwd: Path, *paths: str) -> bool:
    """Restore ``paths`` to their committed state (``git checkout -- <paths>``).

    Returns True on success; False (via ``check=False``) when a pathspec is
    untracked or the checkout otherwise fails, so callers can fall back.
    """
    if not paths:
        return True
    result = _run_git("checkout", "--", *paths, cwd=cwd, check=False)
    return result.returncode == 0


def restore_paths_to_head(cwd: Path, *paths: str) -> bool:
    """Restore paths from ``HEAD`` in both the index and working tree.

    Unlike :func:`checkout_paths`, this also repairs an index deletion.  That
    matters when a temporary main-checkout spool has materialized a legacy
    knowledge ratings migration with ``git rm`` and must return main exactly to
    its committed state after carry-forward.
    """
    if not paths:
        return True
    result = _run_git(
        "restore", "--source=HEAD", "--staged", "--worktree", "--", *paths, cwd=cwd, check=False
    )
    return result.returncode == 0


def rm_file(cwd: Path, relpath: str) -> bool:
    """Stage the removal of ``relpath`` (``git rm --force --quiet -- <relpath>``).

    Returns True on success; False when the file is untracked / not a repo, letting
    callers fall back to a plain unlink.
    """
    result = _run_git("rm", "--force", "--quiet", "--", relpath, cwd=cwd, check=False)
    return result.returncode == 0


def status_porcelain_paths(cwd: Path, *paths: str) -> list[str]:
    """Return ``git status --porcelain`` lines scoped to ``paths`` (empty on failure)."""
    if not paths:
        return []
    result = _run_git("status", "--porcelain", "--", *paths, cwd=cwd, check=False)
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if line.strip()]


def push_branch(
    repo_root: Path,
    branch: str,
    set_upstream: bool = False,
    force: bool = False,
    source_commit: str | None = None,
) -> None:
    """Push a branch to origin.

    Args:
        repo_root: Repository root directory.
        branch: Branch name to push.
        set_upstream: If True, add ``-u`` to track the remote branch.
        force: If True, use ``--force-with-lease`` to allow non-fast-forward pushes.
        source_commit: Optional full immutable commit to deliver instead of re-reading
            a concurrently moving local branch. Upstream still tracks ``branch``.

    Raises:
        GitError: If the push fails.
    """
    args = ["push"]
    if force:
        args.append("--force-with-lease")
    if source_commit is not None:
        if len(source_commit) not in {40, 64} or any(
            c not in "0123456789abcdef" for c in source_commit
        ):
            raise GitError("Pinned push source must be a full commit object ID")
        args.extend(["origin", f"{source_commit}:refs/heads/{branch}"])
    elif set_upstream:
        args.extend(["-u", "origin", branch])
    else:
        args.extend(["origin", branch])
    _run_git_with_retry(*args, cwd=repo_root)
    if source_commit is not None and set_upstream:
        _run_git("config", f"branch.{branch}.remote", "origin", cwd=repo_root)
        _run_git("config", f"branch.{branch}.merge", f"refs/heads/{branch}", cwd=repo_root)


def checkout(repo_root: Path, branch: str) -> None:
    """Check out a branch.

    Args:
        repo_root: Repository root directory.
        branch: Branch name to check out.

    Raises:
        GitError: If the checkout fails.
    """
    _run_git("checkout", branch, cwd=repo_root)


def checkout_detach(repo_root: Path) -> None:
    """Detach HEAD from the current branch.

    Raises:
        GitError: If the detach fails.
    """
    _run_git("checkout", "--detach", cwd=repo_root)


def merge_base(repo_root: Path, ref_a: str, ref_b: str) -> str:
    """Return the merge base commit of two refs.

    Raises:
        GitError: If the merge-base fails.
    """
    result = _run_git("merge-base", ref_a, ref_b, cwd=repo_root)
    return result.stdout.strip()


def rev_parse(repo_root: Path, ref: str) -> str:
    """Resolve a ref to its commit SHA.

    Raises:
        GitError: If the rev-parse fails.
    """
    result = _run_git("rev-parse", ref, cwd=repo_root)
    return result.stdout.strip()


def fetch_ref(repo_root: Path, remote: str, refspec: str, *, isolated: bool = False) -> None:
    """Fetch a specific refspec from a remote.

    Args:
        repo_root: Repository root directory.
        remote: Remote name (e.g. "origin").
        refspec: Refspec to fetch (e.g. "branch:branch").
        isolated: Disable configured tracking mappings, tag following and pruning.

    Raises:
        GitError: If the fetch fails.
    """
    if isolated:
        _run_git("fetch", "--refmap=", "--no-tags", "--no-prune", remote, refspec, cwd=repo_root)
    else:
        _run_git("fetch", remote, refspec, cwd=repo_root)


def has_remote(repo_root: Path) -> bool:
    """Check whether the repo has any configured remotes."""
    result = _run_git("remote", cwd=repo_root, check=False)
    return result.returncode == 0 and bool(result.stdout.strip())


def diff_stat(repo_root: Path) -> str:
    """Return the ``git diff`` output for the working tree.

    Returns empty string if diff fails or there are no changes.
    """
    result = _run_git("diff", cwd=repo_root, check=False)
    return result.stdout if result.returncode == 0 else ""


def diff_stat_between(repo_root: Path, base: str, head: str) -> str:
    """Return ``git diff --stat base...head`` output.

    Returns empty string if diff fails or there are no changes.
    """
    result = _run_git("diff", "--stat", f"{base}...{head}", cwd=repo_root, check=False)
    return result.stdout if result.returncode == 0 else ""


def changed_files(repo_root: Path, base: str, head: str) -> list[tuple[str, int, int]]:
    """Return each path of ``base...head`` with its added and deleted lines.

    A binary file counts no lines. A rename appears under its new path. Returns
    an empty list when git cannot compute the diff.
    """
    result = _run_git("diff", "--numstat", "-z", f"{base}...{head}", cwd=repo_root, check=False)
    if result.returncode:
        return []
    found = []
    parts = iter(result.stdout.split("\0"))
    for part in parts:
        if not part:
            continue
        added, deleted, path = part.split("\t", 2)
        if not path:  # A rename lists the old and the new path as fields of their own.
            next(parts, "")
            path = next(parts, "")
        found.append(
            (path, int(added) if added != "-" else 0, int(deleted) if deleted != "-" else 0)
        )
    return found


def diff_between(repo_root: Path, base: str, head: str) -> str:
    """Return ``git diff base...head`` output (full diff, not stat).

    Returns empty string if diff fails or there are no changes.
    """
    result = _run_git("diff", f"{base}...{head}", cwd=repo_root, check=False)
    return result.stdout if result.returncode == 0 else ""


def diff_between_checked(repo_root: Path, base: str, head: str) -> str:
    """Return ``git diff base...head`` and raise when git cannot compute it."""

    return _run_git("diff", f"{base}...{head}", cwd=repo_root).stdout


def has_merge_commit_between(repo_root: Path, base: str, head: str) -> bool:
    """Return whether the ancestry path from *base* to *head* contains a merge.

    Callers first establish that ``base`` is an ancestor of ``head``.  Keeping
    this query in the git layer lets review-input selection fail open when git
    cannot establish a trustworthy incremental lineage.
    """

    result = _run_git("rev-list", "--merges", f"{base}..{head}", cwd=repo_root)
    return bool(result.stdout.strip())


def diff_worktree(repo_root: Path, *, staged: bool = False) -> str:
    """Return ``git diff`` output for the working tree (or the staged index).

    Args:
        repo_root: Repository root directory (or any dir inside the repo).
        staged: If True, diff the staged index (``git diff --staged``) instead
            of the unstaged working tree.

    Returns:
        The raw diff text (empty string when there are no changes).

    Raises:
        GitError: If the diff command fails (e.g. not a git repository). Callers
            surface this rather than confusing it with an empty diff.
    """
    args = ["diff"]
    if staged:
        args.append("--staged")
    result = _run_git(*args, cwd=repo_root)
    return result.stdout


def pull_ff_only(repo_root: Path) -> subprocess.CompletedProcess[str]:
    """Pull with fast-forward only.

    Returns the CompletedProcess so callers can inspect stderr on failure.
    Does not raise on failure.
    """
    return _run_git("pull", "--ff-only", "--quiet", cwd=repo_root, check=False)


def merge_squash(repo_root: Path, branch: str) -> None:
    """Squash-merge a branch into the current branch.

    Raises:
        GitError: If the merge fails.
    """
    _run_git("merge", "--squash", branch, cwd=repo_root)


def commit_no_edit(repo_root: Path) -> None:
    """Create a commit using the default merge message.

    Raises:
        GitError: If the commit fails.
    """
    _run_git("commit", "--no-edit", cwd=repo_root)


def push(repo_root: Path) -> None:
    """Push the current branch to origin.

    Raises:
        GitError: If the push fails.
    """
    _run_git("push", cwd=repo_root)


def merge_ff_only(repo_root: Path, ref: str) -> None:
    """Fast-forward merge a ref into the current branch.

    Raises:
        GitError: If the merge fails (not fast-forwardable).
    """
    _run_git("merge", "--ff-only", ref, cwd=repo_root)


def merge_no_edit(repo_root: Path, branch: str) -> None:
    """Merge a branch without opening an editor.

    Raises:
        GitError: If the merge fails.
    """
    _run_git("merge", "--no-edit", branch, cwd=repo_root)


def stash(repo_root: Path) -> subprocess.CompletedProcess[str]:
    """Stash local changes. Returns CompletedProcess (no raise on failure).

    Retries transient index-lock contention (C3).
    """
    return _run_git_with_retry("stash", "--quiet", cwd=repo_root, check=False)


def stash_pop(repo_root: Path) -> subprocess.CompletedProcess[str]:
    """Pop the top stash entry. Returns CompletedProcess (no raise on failure).

    Retries transient index-lock contention (C3).
    """
    return _run_git_with_retry("stash", "pop", "--quiet", cwd=repo_root, check=False)


def upstream_tracking_status(repo_root: Path, branch: str) -> str | None:
    """Return the upstream tracking status for a branch.

    Returns the short tracking indicator (e.g. "gone", ">", "<>") or
    None if the branch has no upstream or the check fails.
    """
    result = _run_git(
        "for-each-ref",
        "--format=%(upstream:trackshort)",
        f"refs/heads/{branch}",
        cwd=repo_root,
        check=False,
    )
    status = result.stdout.strip()
    return status if status else None


def get_git_common_dir(path: Path) -> str | None:
    """Return the *common* git directory for *path*, or None on failure.

    Unlike :func:`get_git_dir` (which in a linked worktree returns that
    worktree's private git dir), this returns the shared common dir — the main
    repo's ``.git`` — where common hooks live (``<common-dir>/hooks``). The
    result may be relative to *path*; callers resolve it against the worktree.
    """
    result = _run_git("rev-parse", "--git-common-dir", cwd=path, check=False)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def get_config_value(path: Path, key: str, *, worktree: bool = False) -> str | None:
    """Return a git config value, or None if unset/unreadable.

    With ``worktree=True`` reads the ``--worktree`` scope, which requires
    ``extensions.worktreeConfig`` to be enabled — when it is not, git errors and
    this returns None (treated as "unset").
    """
    args = ["config"]
    if worktree:
        args.append("--worktree")
    args.extend(["--get", key])
    result = _run_git(*args, cwd=path, check=False)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def set_config_value(path: Path, key: str, value: str, *, worktree: bool = False) -> bool:
    """Set a git config value; return whether it succeeded.

    With ``worktree=True`` writes the ``--worktree`` scope (requires
    ``extensions.worktreeConfig``). Never raises — returns False on any failure
    so callers can gracefully skip an optional feature on old/locked-down git.
    """
    args = ["config"]
    if worktree:
        args.append("--worktree")
    args.extend([key, value])
    result = _run_git(*args, cwd=path, check=False)
    return result.returncode == 0


def unset_config_value(path: Path, key: str, *, worktree: bool = False) -> bool:
    """Unset a git config value (``git config --unset``); return success.

    With ``worktree=True`` targets the ``--worktree`` scope. Never raises —
    returns False on any failure (including the key already being absent, which
    git reports as exit code 5), so callers can best-effort roll back an optional
    config change without extra guarding.
    """
    args = ["config"]
    if worktree:
        args.append("--worktree")
    args.extend(["--unset", key])
    result = _run_git(*args, cwd=path, check=False)
    return result.returncode == 0
