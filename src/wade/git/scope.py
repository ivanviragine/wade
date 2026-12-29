"""Bounded read-only evidence for comparing an ordinary checkout with its brief."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

from wade.git.checkout import _read, _read_bytes
from wade.git.repo import GitError
from wade.models.continuity import Snapshot
from wade.models.scope import WorkDiff

_LIMIT = 64 * 1024
_DIFF = (
    "--no-replace-objects",
    "--literal-pathspecs",
    "diff",
    "--no-color",
    "--no-ext-diff",
    "--no-textconv",
    "--no-renames",
    "--full-index",
)


def _untracked(path: Path) -> bytes | None:
    if path.is_symlink() or not path.is_file():
        return None
    with path.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
        if b"\0" in data:
            return None
        return data


def local_stamp(state: Snapshot, paths: tuple[str, ...] | set[str]) -> str:
    """Hide stale reminders cheaply. Creation always rechecks the full comparison."""
    digest = hashlib.sha256()
    for change in state.changes:
        if change.path not in paths:
            continue
        digest.update(change.model_dump_json().encode())
        try:
            info = (state.checkout.path / change.path).lstat()
        except FileNotFoundError:
            continue
        digest.update(str((info.st_size, info.st_mtime_ns, info.st_mode)).encode())
    return digest.hexdigest()


def visible_patch(
    root: Path,
    options: tuple[str, ...],
    include: Callable[[str], bool],
    known: set[str],
    *,
    tracker_file: str | None = None,
) -> tuple[list[str], bytes, bool]:
    """Filter names before reading any patch. A literal path can also match descendants."""
    raw = _read(root, *_DIFF, *options, "--name-only", "-z", "--")
    names = set(raw.rstrip("\0").split("\0")) if raw else set()
    visible = {name for name in names if name != tracker_file and include(name)}
    hidden = names - visible
    parents = {parent.as_posix() for name in hidden for parent in Path(name).parents}
    allowed = sorted(visible - parents)
    allowed = [p for p in allowed if p in known] + [p for p in allowed if p not in known][
        : 128 - len(known)
    ]
    patch = _read_bytes(root, *_DIFF, *options, "--", *allowed) if allowed else b""
    if tracker_file:
        names.discard(tracker_file)
    partial = (
        len(allowed) != len(names) or b"Binary files " in patch or b"Subproject commit " in patch
    )
    return allowed, patch, partial


def compare(
    state: Snapshot,
    revision: str,
    include: Callable[[str], bool],
    *,
    tracker_file: str | None = None,
) -> WorkDiff:
    """Use the fork point, then the index, working edits and visible new files."""
    root, head = state.checkout.path, state.checkout.head
    if not head:
        raise GitError("Commit a starting point before checking scope.")
    base = _read(root, "--no-replace-objects", "merge-base", revision, head).strip()
    parts = bytearray()
    digest = hashlib.sha256()
    paths: set[str] = set()
    partial = False
    # Include visible dirty paths beyond the excerpt without scanning huge untracked files.
    dirty = {c.path for c in state.changes if c.path != tracker_file and include(c.path)}
    digest.update(local_stamp(state, dirty).encode())

    def add(chunk: bytes) -> None:
        nonlocal partial
        digest.update(hashlib.sha256(chunk).digest())
        left = _LIMIT - len(parts)
        if len(chunk) > left:
            partial = True
        parts.extend(chunk[:left])

    for options in (("--cached", base), ()):
        allowed, patch, omitted = visible_patch(
            root, options, include, paths, tracker_file=tracker_file
        )
        partial |= omitted
        paths.update(allowed)
        if allowed:
            add((b"Index changes\n" if options else b"Unstaged changes\n") + patch)
    for change in state.changes:
        if change.status != "??" or change.path == tracker_file:
            continue
        if not include(change.path) or len(paths) >= 128:
            partial = True
            continue
        data = _untracked(root / change.path)
        if data is None:
            partial = True
            continue
        paths.add(change.path)
        add(f"\nNew file {change.path}\n".encode() + data)
    try:
        text = parts.decode()
    except UnicodeError:
        partial = True
        text = parts.decode(errors="replace")
    return WorkDiff(
        base=base,
        paths=tuple(sorted(paths)),
        digest=digest.hexdigest(),
        excerpt=text,
        partial=partial,
    )
