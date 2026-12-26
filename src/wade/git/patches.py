"""The lines of one changed file, for a person to read. Never runs a repository's diff tools."""

from __future__ import annotations

from pathlib import Path

from wade.git.repo import GitError, _run_git

_MOST = 5_000_000  # Bytes.
_DIFF = (
    *("-c", "core.quotepath=off", "diff"),
    *("--no-ext-diff", "--no-textconv", "--no-color", "-U3"),
    *("--src-prefix=a/", "--dst-prefix=b/"),
)


def _only(path: str) -> str:
    return f":(top,literal){path}"


def _changed(root: Path, since: str, path: str) -> str:
    """Git reads a folder's name as every file in it, and the caller allowed only one file."""
    names = _run_git("diff", "--name-only", "-z", since, "--", _only(path), cwd=root).stdout
    if names != f"{path}\0":
        return ""
    return _run_git(*_DIFF, since, "--", _only(path), cwd=root, errors="replace").stdout


def committed(root: Path, base: str, head: str, path: str) -> str:
    return _changed(root, f"{base}...{head}", path)


def lines(root: Path, head: str, path: str) -> list[str]:
    """A file at one commit. Nothing if this computer has no such commit or file."""
    found = _run_git("cat-file", "blob", f"{head}:{path}", cwd=root, check=False, errors="replace")
    return [] if found.returncode or len(found.stdout) > _MOST else found.stdout.split("\n")


def working(root: Path, path: str) -> str:
    """Staged and unstaged edits since the last commit. A new file counts as all of its lines."""
    if changed := _changed(root, "HEAD", path):
        return changed
    listed = _run_git(
        "ls-files", "--others", "--exclude-standard", "-z", "--", _only(path), cwd=root
    ).stdout
    # Reading through a link could leave the checkout.
    if path not in listed.split("\0") or (root / path).is_symlink():
        return ""
    if (root / path).stat().st_size > _MOST:
        raise GitError("This new file is too long to show here. Open it in your editor.")
    # Git reports a difference between two files as exit code 1.
    return _run_git(
        *_DIFF, "--no-index", "--", "/dev/null", path, cwd=root, check=False, errors="replace"
    ).stdout
