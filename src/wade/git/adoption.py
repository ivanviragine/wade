"""Copy the selected changes without switching, staging or stashing the source checkout."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel

from wade.git import delivery_work
from wade.git.checkout import _read, snapshot
from wade.git.delivery import remote_target
from wade.git.delivery_work import _git
from wade.git.repo import GitError
from wade.models.continuity import Checkout
from wade.models.run import Adoption, Pull, Run


class Changes(BaseModel):
    material: Adoption
    commits: tuple[str, ...]
    paths: tuple[str, ...]
    stat: str
    patch: str | None
    working: tuple[str, ...]


@contextmanager
def _scratch_objects(place: Checkout) -> Iterator[Path]:
    """Read local history without leaving rejected changes in the object store."""
    with TemporaryDirectory(prefix="wade-preview-") as folder:
        objects = Path(folder) / "objects"
        (objects / "info").mkdir(parents=True)
        (objects / "info/alternates").write_text(str(place.common_dir / "objects") + "\n")
        yield objects


def _working_tree(source: Checkout, omit: tuple[str, ...], objects: Path | None = None) -> str:
    """Git's own clean filters and ignore rules, with a private index based on HEAD."""
    assert source.head
    root = source.path
    if _read(root, "ls-files", "-u"):
        raise GitError("Resolve the source checkout's conflicts before adoption.")
    with TemporaryDirectory(prefix="wade-index-") as folder:
        index = Path(folder) / "index"
        _git(root, "read-tree", source.head, index=index, objects=objects)
        skip = [f":(exclude,top,literal){p}" for p in omit]
        _git(root, "add", "--all", "--", ".", *skip, index=index, objects=objects)
        # An uninitialized submodule has no working files. Preserve the
        # selected gitlink from the source index when constructing its copy.
        for entry in _read(root, "ls-files", "--stage", "-z").split("\0"):
            if not entry.startswith("160000 "):
                continue
            metadata, name = entry.split("\t", 1)
            directory = root / name
            if name in omit or directory.is_symlink():
                continue
            if directory.exists():
                if not directory.is_dir() or any(directory.iterdir()):
                    continue
            elif _read(root, "ls-tree", source.head, "--", ":(literal)" + name).startswith(
                "160000 "
            ):
                # Preserve a deletion of an existing submodule.
                continue
            oid = metadata.split()[1]
            _git(
                root,
                "update-index",
                "--add",
                "--cacheinfo",
                "160000",
                oid,
                name,
                index=index,
                objects=objects,
            )
        return _git(root, "write-tree", index=index, objects=objects)


def capture(
    place: Checkout,
    base: str,
    pull: Pull | None,
    omit: tuple[str, ...],
    included: Callable[[str], bool],
    *,
    diff: bool,
) -> Changes:
    root = place.path
    remote = bool(pull and pull.branch != place.branch)
    if pull:
        tip = remote_target(root, pull.branch)[2]
        if tip != pull.head:
            raise GitError("The PR and its origin branch differ. Refresh the PR.")
        if remote:
            place = place.model_copy(update={"branch": pull.branch, "head": tip})
        elif not place.head or not delivery_work.ancestor(root, tip, place.head):
            raise GitError("The local branch does not include the published PR. Sync it first.")
    if not place.head:
        raise GitError("Adoption needs a starting commit.")
    head = place.head
    fork = _read(root, "--no-replace-objects", "merge-base", base, head).strip()
    working: tuple[str, ...] = ()
    if not remote:
        state = snapshot(root)
        if state.checkout != place:
            raise GitError("The source changed. Refresh the adoption preview.")
        working = tuple(
            p for c in state.changes for p in (c.path, c.original_path) if p and p not in omit
        )
    # Pushing a branch also transfers intermediate commits. A file deleted
    # before the tip can still be present in one of their trees.
    touched = _read(
        root,
        "--no-replace-objects",
        "log",
        "--format=",
        "--name-only",
        "--no-renames",
        "--cc",
        "-z",
        f"{base}..{head}",
        "--",
    )
    committed = tuple(dict.fromkeys(p for p in touched.split("\0") if p))
    if any(not included(p) for p in (*committed, *working)):
        raise GitError("This change includes excluded paths. Separate that work first.")
    delivery_work.protect(root, (*committed, *working))
    with _scratch_objects(place) as objects:
        tree = (
            _working_tree(place, omit, objects)
            if working
            else _git(root, "rev-parse", head + "^{tree}")
        )

        def compare(*options: str) -> str:
            return _git(
                root,
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                *options,
                fork,
                tree,
                "--",
                objects=objects,
            )

        raw = compare("--raw", "--no-renames", "-z").split("\0")
        paths = tuple(raw[1::2])
        if not paths:
            raise GitError("Nothing to adopt relative to the selected base.")
        if not set(paths).issubset((*committed, *working)):
            raise GitError("Additional files appeared. Refresh the source preview.")
        stat = compare("--stat", "--stat-width=120", "--stat-name-width=90")
        patch = compare("--full-index") if diff else None
    commits = _read(root, "--no-replace-objects", "log", "--format=%h %s", f"{base}..{head}", "--")
    return Changes(
        material=Adoption(source=place, tree=tree, remote_only=remote, omit=omit),
        commits=tuple(commits.splitlines()),
        paths=paths,
        stat=stat,
        patch=patch,
        working=working,
    )


def current(material: Adoption) -> bool:
    source = material.source
    if material.remote_only:
        if source.branch and remote_target(source.path, source.branch)[2] == source.head:
            return True
    elif snapshot(source.path).checkout == source:
        with _scratch_objects(source) as objects:
            if _working_tree(source, material.omit, objects) == material.tree:
                return True
    return False


def verify(material: Adoption) -> None:
    if not current(material):
        raise GitError("The source changed again during approval. Check the latest edits.")


def retain(run: Run) -> None:
    """Keep both objects reachable while a plan or a human decision is pending."""
    item = run.adoption
    assert item and item.source.head
    if not item.remote_only and _working_tree(item.source, item.omit) != item.tree:
        raise GitError("The source changed before copying. Refresh the adoption preview.")
    ref = f"refs/wade/recovery/{run.id}/adopted"
    _git(run.root, "update-ref", ref + "/head", item.source.head)
    _git(run.root, "update-ref", ref + "/tree", item.tree)


def apply(run: Run) -> None:
    """Merge the original commits, then submit the working delta through normal hooks."""
    item = run.adoption
    assert item and item.source.head
    path = run.checkout
    source = item.source.head
    tip = delivery_work.clean(run)
    if not delivery_work.ancestor(path, source, tip):
        try:
            _git(path, "merge", "--no-edit", "-m", "chore: integrate adopted work", source)
        except GitError as exc:
            raise GitError(f"Finish the merge in {path} and resume. {exc}") from exc
        if not delivery_work.ancestor(path, source, delivery_work.clean(run)):
            raise GitError("The task checkout does not include the approved commits.")
    if item.tree == _git(path, "rev-parse", source + "^{tree}"):
        return
    with TemporaryDirectory(prefix="wade-adopt-") as directory:
        patch = Path(directory) / "working.diff"
        _git(
            path,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--binary",
            "--full-index",
            "--no-renames",
            f"--output={patch}",
            source,
            item.tree,
            "--",
        )
        try:
            _git(path, "apply", "--index", "--3way", "--whitespace=nowarn", str(patch))
        except GitError as exc:
            if _read(path, "ls-files", "-u"):
                run.adoption = item.model_copy(update={"applied": True})
            raise GitError(f"Inspect the copied edits in {path} before resuming. {exc}") from exc
