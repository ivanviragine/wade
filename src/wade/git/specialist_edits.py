"""Turn exact specialist replacements into one checked Git patch."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from wade.git import candidate, delivery_work
from wade.git.checkout import _read
from wade.git.delivery import committed_file
from wade.git.delivery_work import _git
from wade.git.repo import GitError
from wade.models.run import Edit, Run, TestFirst


def _updated(root: Path, head: str, edits: tuple[Edit, ...]) -> dict[str, str]:
    files: dict[str, str] = {}
    for edit in edits:
        name = edit.path
        path = root / name
        if (
            not name
            or name.startswith("/")
            or set(name.split("/")) & {"", ".", "..", ".git", ".wade", ".wade.yml"}
            or path.resolve() != path
            or "\0" in edit.after
        ):
            raise GitError("Invalid specialist file. Use a plain repository path.")
        if name not in files:
            data = committed_file(root, head, name)
            if data is None:
                if (
                    edit.before
                    or path.exists()
                    or path.is_symlink()
                    or _read(root, "check-ignore", "--", name, optional=True)
                ):
                    raise GitError(f"Cannot create {name}. Check the existing files.")
                files[name] = edit.after
                continue
            files[name] = data.decode("utf-8")
        if not edit.before or files[name].count(edit.before) != 1:
            raise GitError(f"The specialist edit does not match exactly once in {name}.")
        files[name] = files[name].replace(edit.before, edit.after, 1)
    return files


def apply(
    run: Run, edits: tuple[Edit, ...], validate: Callable[[str], None], *, refresh: bool = False
) -> str:
    """Validate the entire change in a temporary index before touching the checkout."""
    root = run.checkout
    state = candidate.inspect(run)
    current = candidate.snapshot_fingerprint(state)
    head = state.checkout.head
    if not head or head != run.head:
        raise GitError("The checkout changed while waiting for the specialist.")
    paths = tuple(e.path for e in edits)
    delivery_work.protect(root, paths)
    changed = {p for c in state.changes for p in (c.path, c.original_path) if p}
    if changed and (not refresh or not changed.issubset(paths)):
        raise GitError("Review the other changes in this checkout before continuing.")
    with TemporaryDirectory(prefix="wade-edits-") as directory:
        temp = Path(directory)
        index, proposed = temp / "index", temp / "replacement"
        _git(root, "read-tree", head, index=index)
        if changed:
            _git(root, "--literal-pathspecs", "add", "--", *sorted(changed), index=index)
            head = _git(root, "write-tree", index=index)
        files = _updated(root, head, edits)
        for name, contents in files.items():
            proposed.write_bytes(contents.encode())
            mode = delivery_work.blobs(root, head, (name,)).partition(" ")[0] or "100644"
            blob = _git(root, "hash-object", "-w", "--no-filters", str(proposed))
            _git(root, "update-index", "--add", "--cacheinfo", mode, blob, name, index=index)
        tree = _git(root, "write-tree", index=index)
        if set(delivery_work.paths(root, head, tree)) != set(files):
            raise GitError("The specialist change did not match the proposed files.")
        validate(tree)
    _apply_tree(run, head, tree, refreshed=current if changed else None)
    return tree


def _apply_tree(run: Run, head: str, tree: str, *, refreshed: str | None = None) -> None:
    root = run.checkout
    with TemporaryDirectory(prefix="wade-patch-") as directory:
        patch = Path(directory) / "changes.diff"
        _git(
            root,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--binary",
            "--full-index",
            "--no-renames",
            f"--output={patch}",
            head,
            tree,
            "--",
        )
        if candidate.fingerprint(run) != (refreshed or run.fingerprint):
            raise GitError("Work changed before applying the specialist edit. Inspect it first.")
        if refreshed:
            # Apply against the refreshed worktree without replacing staged changes.
            _git(root, "apply", "--whitespace=nowarn", str(patch))
            index = Path(directory) / "index"
            _git(root, "read-tree", head, index=index)
            _git(root, "add", "--all", index=index)
            if _git(root, "write-tree", index=index) != tree:
                raise GitError(
                    "Work changed during the specialist edit. Inspect the preserved work."
                )
            return
        _git(root, "apply", "--index", "--whitespace=nowarn", str(patch))
    if (
        _git(root, "write-tree") != tree
        or _git(root, "diff", "--name-only")
        or _git(root, "ls-files", "--others", "--exclude-standard")
    ):
        raise GitError("Work changed during the specialist edit. Inspect the preserved work.")


def comparison_start(run: Run) -> str:
    """Give both branches the demonstrated test without committing failing code for delivery."""
    if not run.test_first:
        return delivery_work.clean(run)
    test = run.test_first
    if test_tree(run, test.paths) != test.tree or candidate.fingerprint(run) != run.fingerprint:
        raise GitError("The demonstrated test changed. Inspect it before comparison.")
    root = run.checkout
    # After a developer correction the approved test may still be unstaged.
    if _git(root, "write-tree") != test.tree:
        _git(root, "--literal-pathspecs", "add", "--", *test.paths)
        if _git(root, "write-tree") != test.tree:
            raise GitError("Check the staged regression test before comparing.")
    return _git(root, "commit-tree", test.tree, "-p", run.start, "-m", "Local test case")


def save_alternative(run: Run, tree: str) -> str:
    """Keep a local snapshot only. The selected edits must go through a real commit."""
    root = run.checkout
    if not run.branch.startswith("wade-alt/") or _git(root, "write-tree") != tree:
        raise GitError("The proposed edits changed. Inspect the retained files.")
    head = _git(root, "commit-tree", tree, "-p", run.start, "-m", "Local comparison")
    _git(root, "update-ref", "--no-deref", f"refs/heads/{run.branch}", head, run.start)
    if delivery_work.clean(run) != head:
        raise GitError("The comparison changed. Inspect the checkout.")
    return head


def stage_alternative(run: Run, start: str, selected: str) -> None:
    """Copy only the selected change into the prepared checkout, preserving local files."""
    root = run.checkout
    if _git(root, "write-tree") != _git(root, "rev-parse", f"{start}^{{tree}}"):
        raise GitError("The starting files changed. Inspect the task checkout.")
    _apply_tree(run, start, _git(root, "rev-parse", f"{selected}^{{tree}}"))


def test_tree(run: Run, paths: tuple[str, ...]) -> str:
    """Snapshot the proposed tests, including any approved developer corrections."""
    root = run.checkout
    state = candidate.inspect(run)
    names = {p for c in state.changes for p in (c.path, c.original_path) if p}
    if state.checkout.head != run.start or names != set(paths):
        raise GitError("Keep just the proposed tests on the starting code before resuming.")
    delivery_work.protect(root, paths)
    if any((root / p).resolve() != root / p or not (root / p).is_file() for p in paths):
        raise GitError("Keep the test changes in regular files.")
    with TemporaryDirectory(prefix="wade-test-") as directory:
        index = Path(directory) / "index"
        _git(root, "read-tree", run.start, index=index)
        _git(root, "--literal-pathspecs", "add", "--", *paths, index=index)
        tree = _git(root, "write-tree", index=index)
    if set(delivery_work.paths(root, run.start, tree)) != names:
        raise GitError("The proposed test changes are incomplete.")
    return tree


def preserve_test(run: Run, tree: str) -> None:
    """Keep the small test-only tree reachable while the implementation is parked."""
    _git(run.checkout, "update-ref", f"refs/wade/recovery/{run.id}/test", tree)


def includes_test(run: Run, test: TestFirst) -> bool:
    """Keep the demonstrated edit and allow other tests in the same files."""
    if not run.head:
        return False
    root = run.checkout
    if delivery_work.blobs(root, run.head, test.paths) == delivery_work.blobs(
        root, test.tree, test.paths
    ):
        return True
    modified = []
    for name in test.paths:
        if committed_file(root, run.start, name) is not None:
            modified.append(name)
            continue
        # Reversing a creation would delete the entire file. Require the original
        # block on full lines so that a commented-out assertion cannot match.
        original = committed_file(root, test.tree, name)
        current = committed_file(root, run.head, name)
        if not original or not current:
            return False
        block = b"\n" + original.removesuffix(b"\n") + b"\n"
        if block not in b"\n" + current + b"\n":
            return False
    if not modified:
        return True
    with TemporaryDirectory(prefix="wade-test-") as directory:
        index = Path(directory) / "index"
        patch = Path(directory) / "test.diff"
        _git(root, "read-tree", run.head, index=index)
        _git(
            root,
            "--literal-pathspecs",
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--unified=1",
            "--binary",
            f"--output={patch}",
            run.start,
            test.tree,
            "--",
            *modified,
        )
        try:
            # Keep the context above, but allow new siblings beyond a hunk at EOF.
            _git(
                root,
                "apply",
                "--cached",
                "--reverse",
                "--check",
                "--unidiff-zero",
                str(patch),
                index=index,
            )
        except GitError:
            return False
    return True
