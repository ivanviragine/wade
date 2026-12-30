"""Commit only an initially clean Markdown task file with normal Git hooks."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class CloseCommitError(Exception):
    """Eligibility or candidate-tree safety could not be proven."""


class CloseCommitBaseline(BaseModel):
    model_config = ConfigDict(frozen=True)

    root: Path
    path: Path
    relative_path: str
    head: str
    ref: str
    mode: str
    blob: str
    index_entry: bytes
    flags: bytes


class CloseCommitEligibility(BaseModel):
    baseline: CloseCommitBaseline | None = None
    reason: str = ""


class CloseCommitOutcome(BaseModel):
    attempted: bool = False
    committed: bool = False
    reason: str = ""


def _git(
    root: Path, *args: str, data: bytes | None = None, check: bool = True
) -> subprocess.CompletedProcess[bytes]:
    result = subprocess.run(
        ["git", "--no-replace-objects", *args], cwd=root, input=data, capture_output=True
    )
    if check and result.returncode:
        raise CloseCommitError(result.stderr.decode("utf-8", errors="replace").strip()[:2000])
    return result


def _oid(data: bytes) -> str:
    value = data.strip()
    if not re.fullmatch(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})", value):
        raise CloseCommitError("Git returned an invalid object ID")
    return value.decode("ascii")


def _index_entry(root: Path, relative: str) -> tuple[str, str, bytes, bytes]:
    entry = _git(root, "--literal-pathspecs", "ls-files", "--stage", "-z", "--", relative).stdout
    records = entry.rstrip(b"\0").split(b"\0")
    if len(records) != 1 or b"\t" not in records[0]:
        raise CloseCommitError("task file is untracked or has unresolved index entries")
    header, path = records[0].split(b"\t", 1)
    fields = header.split()
    if len(fields) != 3 or fields[2] != b"0" or os.fsdecode(path) != relative:
        raise CloseCommitError("task file does not have one ordinary stage-0 index entry")
    mode, blob = fields[:2]
    if mode not in {b"100644", b"100755"}:
        raise CloseCommitError("task file is not a tracked regular file")
    flags = _git(root, "--literal-pathspecs", "ls-files", "-v", "-z", "--", relative).stdout
    if flags != b"H " + os.fsencode(relative) + b"\0":
        raise CloseCommitError("task file has hidden or unsupported index flags")
    return mode.decode("ascii"), _oid(blob), entry, flags


def _tree_entry(root: Path, commit: str, relative: str) -> tuple[str, str]:
    output = _git(root, "--literal-pathspecs", "ls-tree", "-z", commit, "--", relative).stdout
    records = output.rstrip(b"\0").split(b"\0")
    if len(records) != 1 or b"\t" not in records[0]:
        raise CloseCommitError("task file is not present in the expected tree")
    header, path = records[0].split(b"\t", 1)
    fields = header.split()
    if len(fields) != 3 or fields[1] != b"blob" or os.fsdecode(path) != relative:
        raise CloseCommitError("task tree entry could not be proven")
    return fields[0].decode("ascii"), _oid(fields[2])


def _ref(root: Path) -> str:
    result = _git(root, "symbolic-ref", "--quiet", "HEAD", check=False)
    return os.fsdecode(result.stdout.removesuffix(b"\n")) if result.returncode == 0 else "HEAD"


def _check_replacements(root: Path) -> None:
    if _git(root, "replace", "--list").stdout.strip():
        raise CloseCommitError("replacement objects make auto-commit ineligible")


def _check_operation(root: Path) -> None:
    _check_replacements(root)
    for marker in (
        "MERGE_HEAD",
        "CHERRY_PICK_HEAD",
        "REVERT_HEAD",
        "rebase-merge",
        "rebase-apply",
        "sequencer",
        "index.lock",
    ):
        raw = _git(root, "rev-parse", "--git-path", marker).stdout.removesuffix(b"\n")
        path = Path(os.fsdecode(raw))
        if not path.is_absolute():
            path = root / path
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise CloseCommitError(f"repository operation or lock is active ({marker})")


def _file_mode(path: Path) -> str:
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode):
        raise CloseCommitError("task file is not a regular filesystem file")
    return "100755" if mode & 0o111 else "100644"


def inspect_close_commit(path: Path, original: bytes) -> CloseCommitEligibility:
    """Capture a proven clean task baseline without writing the index."""
    try:
        mode = _file_mode(path)
        root = Path(
            os.fsdecode(
                _git(path.parent, "rev-parse", "--show-toplevel").stdout.removesuffix(b"\n")
            )
        )
        relative = path.relative_to(root).as_posix()
        _check_operation(root)
        index_mode, blob, entry, flags = _index_entry(root, relative)
        head = _oid(_git(root, "rev-parse", "--verify", "HEAD").stdout)
        if _tree_entry(root, head, relative) != (index_mode, blob):
            raise CloseCommitError("task file has preexisting staged edits")
        if mode != index_mode or path.read_bytes() != original:
            raise CloseCommitError("task file content or mode changed during inspection")
        working_blob = _oid(
            _git(root, "hash-object", f"--path={relative}", "--stdin", data=original).stdout
        )
        if working_blob != blob:
            raise CloseCommitError("task file has preexisting unstaged edits")
        return CloseCommitEligibility(
            baseline=CloseCommitBaseline(
                root=root,
                path=path,
                relative_path=relative,
                head=head,
                ref=_ref(root),
                mode=index_mode,
                blob=blob,
                index_entry=entry,
                flags=flags,
            )
        )
    except (OSError, ValueError, CloseCommitError) as exc:
        return CloseCommitEligibility(reason=str(exc))


def _check_current(baseline: CloseCommitBaseline, closed: bytes) -> None:
    _check_operation(baseline.root)
    if (
        _oid(_git(baseline.root, "rev-parse", "--verify", "HEAD").stdout) != baseline.head
        or _ref(baseline.root) != baseline.ref
    ):
        raise CloseCommitError("HEAD changed before auto-commit")
    mode, blob, entry, flags = _index_entry(baseline.root, baseline.relative_path)
    if (mode, blob, entry, flags) != (
        baseline.mode,
        baseline.blob,
        baseline.index_entry,
        baseline.flags,
    ):
        raise CloseCommitError("task index entry changed before auto-commit")
    if _file_mode(baseline.path) != baseline.mode or baseline.path.read_bytes() != closed:
        raise CloseCommitError("task file changed before auto-commit")


def commit_close(
    eligibility: CloseCommitEligibility, closed: bytes, task_id: str
) -> CloseCommitOutcome:
    """Inspect what Git committed. Leave all hook changes available to the user."""
    baseline = eligibility.baseline
    if baseline is None:
        return CloseCommitOutcome(reason=eligibility.reason or "Task file was not clean.")
    root, name = baseline.root, baseline.relative_path
    attempted = committed = False
    try:
        expected = _oid(_git(root, "hash-object", f"--path={name}", "--stdin", data=closed).stdout)
        _check_current(baseline, closed)
        attempted = True
        result = _git(
            root,
            "--literal-pathspecs",
            "commit",
            "--only",
            "-m",
            f"chore: close markdown task {task_id}",
            "--",
            name,
            check=False,
        )
        if result.returncode:
            return CloseCommitOutcome(
                attempted=True, reason=result.stderr.decode(errors="replace").strip()
            )
        committed = True
        head = _oid(_git(root, "rev-parse", "HEAD").stdout)
        names = _git(
            root,
            "diff",
            "--name-only",
            "--no-renames",
            "--ignore-submodules=none",
            "-z",
            baseline.head,
            head,
            "--",
        ).stdout
        extras = [os.fsdecode(p) for p in names.split(b"\0") if p and p != os.fsencode(name)]
        try:
            exact = _tree_entry(root, head, name) == (baseline.mode, expected)
        except CloseCommitError:
            exact = False
        if not exact:
            extras.append(name)
        reason = (
            f"Inspect additional changes in commit {head}: {', '.join(extras)}" if extras else ""
        )
        return CloseCommitOutcome(attempted=True, committed=True, reason=reason)
    except (OSError, ValueError, CloseCommitError) as exc:
        if committed:
            return CloseCommitOutcome(
                attempted=True,
                committed=True,
                reason=f"Committed {name}. Check HEAD because the diff could not be read: {exc}",
            )
        return CloseCommitOutcome(attempted=attempted, reason=str(exc))
