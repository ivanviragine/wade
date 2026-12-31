"""Read one checkout without refreshing its index or following another Git caller."""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

from wade.git.repo import GitError, git_environment
from wade.models.continuity import ChangedPath, Checkout, Snapshot


def _read(path: Path, *args: str, optional: bool = False, end: float | None = None) -> str:
    try:
        return _read_bytes(path, *args, optional=optional, end=end).decode("utf-8")
    except UnicodeError as exc:
        raise GitError(f"Cannot decode Git output at {path}: {exc}") from exc


def _read_bytes(path: Path, *args: str, optional: bool = False, end: float | None = None) -> bytes:
    # Hooks can inherit GIT_DIR, GIT_WORK_TREE or GIT_INDEX_FILE from an unrelated
    # checkout. Always discover the repository from the requested directory.
    env = git_environment()
    env["GIT_NO_LAZY_FETCH"] = "1"
    timeout = None if end is None else end - time.monotonic()
    if timeout is not None and timeout <= 0:
        raise GitError(f"Git took too long at {path}.")
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
            cwd=path,
            capture_output=True,
            env=env,
            timeout=timeout,
        )
        if result.returncode == 0:
            return result.stdout
        if optional and result.returncode == 1:
            return b""
    except subprocess.TimeoutExpired:
        raise GitError(f"Git took too long at {path}.") from None
    except OSError as exc:
        raise GitError(f"Cannot read checkout at {path}: {exc}") from exc
    reason = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
    detail = reason[0] if reason else "Check the working directory."
    raise GitError(f"Cannot read Git {args[0]} at {path}: {detail}")


def tracked_file(root: Path, filename: str, *, branch: str | None = None) -> bool:
    """Look at the index and commit too. A staged deletion is not a fresh checkout."""
    if _read(root, "ls-files", "--cached", "--", filename):
        return True
    refs = ["HEAD"]
    if branch:
        refs.append(f"refs/remotes/origin/{branch}")
    for ref in refs:
        commit = _read(
            root, "rev-parse", "--verify", "--quiet", ref + "^{commit}", optional=True
        ).strip()
        if commit and _read(root, "--no-replace-objects", "ls-tree", commit, "--", filename):
            return True
    return False


def ignored_private_file(root: Path, filename: str) -> bool:
    """A tracked file must never be mistaken for a personal preference."""
    if tracked_file(root, filename):
        raise GitError(f"{filename} is tracked. Use an untracked file for private settings.")
    return bool(_read(root, "check-ignore", "--", filename, optional=True))


def exclude_private_file(common: Path, filename: str) -> None:
    """Add one root-only entry to this clone's exclude file, preserving every existing rule."""
    folder = common / "info"
    folder.mkdir(exist_ok=True)
    if folder.is_symlink() or not folder.is_dir():
        raise GitError("Check the Git info directory before saving local settings.")
    exclude = folder / "exclude"
    if exclude.is_symlink() or (exclude.exists() and not exclude.is_file()):
        raise GitError("Expected a regular Git exclude file.")
    fd = os.open(exclude, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "ab") as stream:
        if os.fstat(fd).st_nlink != 1:
            raise GitError("Expected a private Git exclude file.")
        stream.write(f"\n/{filename}\n".encode())


def commit_oid(root: Path, ref: str) -> str:
    """Read a commit ID without replacement-object interpretation."""
    return _read(root, "--no-replace-objects", "rev-parse", "--verify", f"{ref}^{{commit}}").strip()


def parse_origin_repository(raw: str) -> str:
    """Parse a single configured repository URL without contacting the host."""
    scp = re.fullmatch(r"git@([A-Za-z0-9.-]+):([^/]+)/([^/]+)", raw)
    if scp:
        host, owner, name = scp.groups()
    else:
        parsed = urlsplit(raw)
        if (
            parsed.scheme not in {"https", "ssh"}
            or not parsed.hostname
            or parsed.port is not None
            or parsed.query
            or parsed.fragment
            or parsed.password is not None
            or (parsed.scheme == "https" and parsed.username is not None)
            or (parsed.scheme == "ssh" and parsed.username not in {None, "git"})
        ):
            raise GitError("unsupported origin URL; expected a GitHub SSH or HTTPS repository")
        host = parsed.hostname
        parts = parsed.path.strip("/").split("/")
        if len(parts) != 2:
            raise GitError("origin URL must identify exactly one owner/repository")
        owner, name = parts
    name = name.removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host) or not all(
        re.fullmatch(r"[A-Za-z0-9_.-]+", part) and part not in {".", ".."} for part in (owner, name)
    ):
        raise GitError("unsupported origin repository identity")
    return f"{host}/{owner}/{name}".lower()


def is_github_repository(repository: str | None) -> bool:
    """Match the exact host of a normalized host/owner/name from Git."""
    parts = (repository or "").split("/")
    return len(parts) == 3 and parts[0] == "github.com" and all(parts[1:])


def file_stamp(path: Path) -> tuple[int, ...] | None:
    """Notice a file replacement, edit, creation or removal across a bounded read."""
    try:
        current = path.stat()
    except FileNotFoundError:
        return None
    return (
        current.st_dev,
        current.st_ino,
        current.st_size,
        current.st_mtime_ns,
        current.st_ctime_ns,
    )


def origin_config_stamp(common: Path) -> tuple[tuple[int, ...] | None, ...]:
    """Notice concurrent local Git configuration edits without starting another command."""
    return file_stamp(common / "config"), file_stamp(common / "config.worktree")


def origin_repository(path: Path, *, end: float | None = None) -> str | None:
    """Return a unique normalized host/owner/name for origin, when available."""
    return repository_from_urls(origin_urls(path, end=end))


def origin_urls(path: Path, *, end: float | None = None) -> str:
    """Keep the exact config output, including duplicates and trailing newlines."""
    return _read(path, "config", "--get-all", "remote.origin.url", optional=True, end=end)


def repository_from_urls(raw: str) -> str | None:
    urls = raw.splitlines()
    if len(urls) != 1:
        return None
    try:
        return parse_origin_repository(urls[0])
    except (GitError, ValueError):
        return None


def checkout_locations(path: Path, *, end: float | None = None) -> tuple[Path, Path]:
    """Return the physical checkout and shared Git directory, including from subfolders.

    `end` is when Git must have answered, on the monotonic clock. Several calls can share it.
    """
    root, common, _ = _checkout_dirs(path, end=end)
    return root, common


def _checkout_dirs(path: Path, *, end: float | None = None) -> tuple[Path, Path, Path]:
    """Resolve the worktree, common directory and private Git directory together."""
    raw = _read(
        path, "rev-parse", "--show-toplevel", "--git-common-dir", "--absolute-git-dir", end=end
    )
    paths = raw.removesuffix("\n").split("\n")
    if (
        len(paths) != 3
        or not Path(paths[0]).is_absolute()
        or not paths[1]
        or not Path(paths[2]).is_absolute()
    ):
        raise GitError(f"Cannot identify the checkout at {path}.")
    return Path(paths[0]).resolve(), (path / paths[1]).resolve(), Path(paths[2])


def primary_checkout(
    path: Path, *, allow_bare_worktree: bool = False, end: float | None = None
) -> Path:
    """Resolve shared project files from the same repository as the snapshot."""
    return primary_locations(path, allow_bare_worktree=allow_bare_worktree, end=end)[0]


def primary_locations(
    path: Path, *, allow_bare_worktree: bool = False, end: float | None = None
) -> tuple[Path, Path]:
    """Return the primary checkout and its verified shared Git directory."""
    root, common, own = _checkout_dirs(path, end=end)
    # Submodules and separate Git directories can list metadata as the first worktree.
    if own.resolve() == common:
        return root, common
    primary = _read(path, "worktree", "list", "--porcelain", end=end)
    primary = primary.partition("\n\n")[0]
    if "bare" in primary.splitlines():
        if allow_bare_worktree:
            return root, common
        raise GitError("A bare repository has no primary checkout for project settings.")
    first = primary.partition("\n")[0]
    if not first.startswith("worktree "):
        raise GitError(f"Cannot locate the primary checkout at {path}.")
    candidate = Path(first.removeprefix("worktree ")).resolve()
    if candidate == common or checkout_locations(candidate, end=end) != (candidate, common):
        raise GitError("Cannot identify the primary checkout. Run this from the primary checkout.")
    return candidate, common


def checkpoint_root(checkout: Checkout) -> Path:
    """Find project filters without requiring a personal registration."""
    path, common = checkout.path, checkout.common_dir
    if common == path / ".git":
        return path
    # A removed linked worktree can still have a handoff in a normal repository.
    if not path.exists() and common.name == ".git":
        path = common.parent
    root = primary_checkout(path, allow_bare_worktree=True)
    if checkout_locations(root)[1] != common:
        raise GitError("Cannot verify project exclusions for this checkout.")
    return root


def snapshot(path: Path) -> Snapshot:
    """Read branch, HEAD and paths together, including unborn and detached work."""
    return snapshot_with_git_dir(path)[0]


def snapshot_with_git_dir(path: Path) -> tuple[Snapshot, Path]:
    """Keep the private Git directory from the same lookup as the shared one."""
    root, common, private = _checkout_dirs(path)
    raw = _read(
        root, "status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all", "--renames"
    )
    records = iter(raw.removesuffix("\0").split("\0"))
    head = branch = ""
    changes: list[ChangedPath] = []
    for record in records:
        if record.startswith("# branch.oid "):
            head = record.removeprefix("# branch.oid ")
        elif record.startswith("# branch.head "):
            branch = record.removeprefix("# branch.head ")
        elif record.startswith("? "):
            changes.append(ChangedPath(path=record[2:], status="??"))
        elif record.startswith(("1 ", "2 ", "u ")):
            # Each porcelain-v2 record has a fixed header followed by a literal
            # path. A rename has a second NUL-delimited path, even with spaces.
            kind = record[0]
            fields = record.split(" ", {"1": 8, "2": 9, "u": 10}[kind])
            changes.append(
                ChangedPath(
                    path=fields[-1],
                    status=fields[1],
                    original_path=next(records) if kind == "2" else None,
                )
            )
    if not branch or not head:
        raise GitError(f"Missing Git branch information at {root}.")
    state = Snapshot(
        checkout=Checkout(
            common_dir=common,
            path=root,
            repository=origin_repository(root),
            branch=None if branch == "(detached)" else branch,
            head=None if head == "(initial)" else head,
        ),
        changes=tuple(changes),
    )
    return state, private
