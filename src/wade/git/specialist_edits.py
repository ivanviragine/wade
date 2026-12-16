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


def apply(run: Run, edits: tuple[Edit, ...], validate: Callable[[str], None]) -> str:
    """Validate the entire change in a temporary index before touching the checkout."""
    root, head = run.checkout, delivery_work.clean(run)
    if head != run.head:
        raise GitError("The checkout changed while waiting for the specialist.")
    delivery_work.protect(root, tuple(e.path for e in edits))
    files = _updated(root, head, edits)
    with TemporaryDirectory(prefix="wade-edits-") as directory:
        temp = Path(directory)
        index, proposed, patch = temp / "index", temp / "replacement", temp / "changes.diff"
        _git(root, "read-tree", head, index=index)
        for name, contents in files.items():
            proposed.write_bytes(contents.encode())
            mode = delivery_work.blobs(root, head, (name,)).partition(" ")[0] or "100644"
            blob = _git(root, "hash-object", "-w", "--no-filters", str(proposed))
            _git(root, "update-index", "--add", "--cacheinfo", mode, blob, name, index=index)
        tree = _git(root, "write-tree", index=index)
        if set(delivery_work.paths(root, head, tree)) != set(files):
            raise GitError("The specialist change did not match the proposed files.")
        validate(tree)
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
        if candidate.fingerprint(run) != run.fingerprint:
            raise GitError("Work changed before applying the specialist edit. Inspect it first.")
        _git(root, "apply", "--index", "--whitespace=nowarn", str(patch))
    if (
        _git(root, "write-tree") != tree
        or _git(root, "diff", "--name-only")
        or _git(root, "ls-files", "--others", "--exclude-standard")
    ):
        raise GitError("Work changed during the specialist edit. Inspect the preserved work.")
    return tree


def staged_test(run: Run, test: TestFirst) -> bool:
    """Verify only the proposed tests differ from the start, including unstaged files."""
    root = run.checkout
    tree = _git(root, "write-tree")
    return (
        set(delivery_work.paths(root, run.start, tree)) == set(test.paths)
        and delivery_work.blobs(root, tree, test.paths) == test.blobs
        and not _git(root, "diff", "--name-only")
        and not _git(root, "ls-files", "--others", "--exclude-standard")
    )
