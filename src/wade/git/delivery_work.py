"""Git operations on the approved candidate. Keep normal hooks, signing and history."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from wade.git import candidate
from wade.git.checkout import _read, _read_bytes, parse_origin_repository
from wade.git.repo import GitError, git_environment
from wade.git.sync import get_conflicted_files
from wade.models.continuity import Snapshot
from wade.models.run import Run


def _git(path: Path, *args: str, index: Path | None = None, objects: Path | None = None) -> str:
    env = git_environment()
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    if objects:
        env["GIT_OBJECT_DIRECTORY"] = str(objects)
    try:
        result = subprocess.run(
            [
                "git",
                *(
                    ["-c", "core.hooksPath=/dev/null", "-c", "core.splitIndex=false"]
                    if index
                    else []
                ),
                *args,
            ],
            cwd=path,
            capture_output=True,
            env=env,
            timeout=300,
            text=True,
            errors="replace",
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"Git {args[0]} timed out. Verify the result before retrying.") from exc
    if result.returncode:
        message = (result.stdout.strip()[-600:] + "\n" + result.stderr.strip()[-600:]).strip()
        raise GitError(f"Git {args[0]} failed. {message}")
    return result.stdout.strip()


def destination(run: Run) -> str:
    """Verify effective URLs too. A configured push URL can differ from the fetch URL."""
    candidate.verify_source(run)
    if not run.repository:
        raise GitError("A GitHub origin is required to deliver a pull request.")
    verify_destination(run.checkout if run.prepared else run.root, run.repository)
    return run.repository


def verify_destination(path: Path, repository: str) -> None:
    for extra in ([], ["--push"]):
        urls = _read(
            path,
            "remote",
            "get-url",
            *extra,
            "--all",
            "origin",
        ).splitlines()
        if len(urls) != 1:
            raise GitError("Choose one origin destination before delivery.")
        if parse_origin_repository(urls[0]) != repository:
            raise GitError(
                "Origin points to a different destination. Check the fetch and push URLs."
            )


def push_scaffold(root: Path, repository: str, branch: str, head: str) -> None:
    """Only create a previously absent ref. Never replace a branch."""
    verify_destination(root, repository)
    ref = f"refs/heads/{branch}"
    _git(root, "push", "--no-follow-tags", f"--force-with-lease={ref}:", "origin", f"{head}:{ref}")


def ancestor(root: Path, expected: str, tip: str) -> bool:
    return (
        _read(root, "--no-replace-objects", "merge-base", expected, tip, optional=True).strip()
        == expected
    )


def includes(root: Path, tip: str, commit: str) -> bool:
    """Whether a fetched tip has a commit that this computer may never have seen."""
    found = _read(
        root,
        "--no-replace-objects",
        "rev-parse",
        "--verify",
        "--quiet",
        "--end-of-options",
        f"{commit}^{{commit}}",
        optional=True,
    ).strip()
    return bool(found) and ancestor(root, found, tip)


def correction_base(run: Run, base: str) -> str:
    """Compute the PR with only the base integrated, leaving the checkout untouched."""
    if ancestor(run.checkout, base, run.start):
        return run.start
    merged = _read(
        run.checkout,
        "--no-replace-objects",
        "merge-tree",
        "--write-tree",
        run.start,
        base,
        optional=True,
    ).strip()
    # A conflict required a real resolution. Include it in the full assessment.
    return merged or run.start


def paths(root: Path, base: str, head: str) -> tuple[str, ...]:
    """Both sides of a rename matter to the docs and verifier checks."""
    data = _read(
        root, "--no-replace-objects", "diff", "--name-only", "--no-renames", "-z", base, head, "--"
    )
    return tuple(name for name in data.split("\0") if name)


def patch(root: Path, base: str, head: str) -> bytes:
    return _read_bytes(
        root,
        "--no-replace-objects",
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--full-index",
        base,
        head,
        "--",
    )


def blobs(root: Path, head: str, names: tuple[str, ...]) -> str:
    """Unambiguous object IDs for requested verifier and environment files."""
    return _read(
        root, "--no-replace-objects", "--literal-pathspecs", "ls-tree", "-z", head, "--", *names
    )


def protect(root: Path, names: tuple[str, ...]) -> None:
    for name in names:
        if ".git" in Path(name.casefold()).parts:
            raise GitError(f"Git administrative data cannot be published: {name}.")


def gitlinks(root: Path, base: str, head: str) -> tuple[str, ...]:
    """Show the actual outgoing object IDs, not a nested working directory."""
    raw = _read(
        root,
        "diff",
        "--raw",
        "--no-abbrev",
        "--no-renames",
        "--ignore-submodules=none",
        "-z",
        base,
        head,
        "--",
    ).split("\0")
    links = []
    for header, name in zip(raw[::2], raw[1::2], strict=False):
        old, new, before, after, _ = header.removeprefix(":").split()
        if "160000" in (old, new):
            links.append(f"Submodule {name}: {before} → {after}")
    return tuple(links)


def clean_head(state: Snapshot) -> str:
    if not state.checkout.head or state.changes:
        raise GitError(
            f"Worktree changed in {state.checkout.path}. Review the edits before continuing."
        )
    return state.checkout.head


def clean(run: Run) -> str:
    return clean_head(candidate.inspect(run))


def commit(
    run: Run,
    subject: str,
    *,
    on_candidate: Callable[[str, str | None], None] | None = None,
) -> str:
    """Keep recovery refs for the old commit, partial staging and complete proposed tree."""
    root = run.checkout
    state = candidate.inspect(run)
    head = state.checkout.head
    if not head or not ancestor(root, run.start, head):
        raise GitError("The task head no longer includes its approved starting commit.")
    if not state.changes:
        if on_candidate:
            on_candidate(head, None)
        return head
    before = candidate.contents(root, state)
    if candidate.fingerprint(run) != run.fingerprint:
        raise GitError("Work changed since submission. Review the latest edits first.")
    if _read(root, "ls-files", "-u"):
        raise GitError("Resolve the outstanding merge conflicts before submitting.")
    protect(root, tuple(p for c in state.changes for p in (c.path, c.original_path) if p))
    if head != run.start:
        base = (run.trusted or run.preview.target).revision
        common = _git(root, "merge-base", base, head)
        protect(root, paths(root, common, head))
    ref = f"refs/wade/recovery/{run.id}/{run.fingerprint}"
    _git(root, "update-ref", ref + "/head", head)
    _git(root, "update-ref", ref + "/index", _git(root, "write-tree"))
    _git(root, "add", "--all", "--", ".")
    staged = candidate.fingerprint(run)
    tree = _git(root, "write-tree")
    _git(root, "update-ref", ref + "/tree", tree)
    changed = paths(root, head, tree)
    protect(root, changed)
    submitted = {p for item in state.changes for p in (item.path, item.original_path)}
    if not submitted.issuperset(changed) or candidate.contents(root, state) != before:
        raise GitError("Work changed during staging. Inspect the staged files before resuming.")
    if not changed:
        raise GitError("No eligible changes to commit. Inspect the index and working files.")
    if _read(root, "diff", "--name-only") or _read(
        root, "ls-files", "--others", "--exclude-standard"
    ):
        raise GitError("Files changed during staging. Inspect the checkout and submit again.")
    if on_candidate:
        on_candidate(tree, staged)
    try:
        _git(root, "commit", "-m", subject)
    except GitError as exc:
        raise GitError(
            f"{exc} Inspect the staged work in {root}. The previous index is saved at {ref}/index."
        ) from exc
    result = clean(run)
    if _git(root, "rev-parse", result + "^{tree}", result + "^").splitlines() != [tree, head]:
        raise GitError(
            "A hook changed the candidate. Inspect the resulting commit before continuing."
        )
    return result


def sync(run: Run, base: str) -> str:
    """Skip an already integrated base. Leave conflicting files available for judgment."""
    root = run.checkout
    head = clean(run)
    if not ancestor(root, base, head):
        try:
            _git(root, "merge", "--no-edit", "-m", "chore: sync the delivery base", base)
        except GitError as exc:
            if conflicts := get_conflicted_files(root):
                raise GitError(
                    f"The updated base conflicts in {', '.join(conflicts)}. "
                    f"Resume to resolve this in {root}."
                ) from exc
            raise GitError(
                f"Could not sync the base. Inspect and resolve in {root}. {exc}"
            ) from exc
        head = clean(run)
        if not ancestor(root, base, head):
            raise GitError("The selected base is missing from the candidate.")
    changed = paths(root, base, head)
    if not changed:
        raise GitError("No changes relative to the target branch. Nothing to publish.")
    protect(root, changed)
    return head


def messages(root: Path, base: str, head: str) -> str:
    return _read(root, "--no-replace-objects", "log", "--format=%B", f"{base}..{head}")


def push(run: Run, head: str, expected: str | None) -> None:
    """Use a compare-and-swap lease only after proving a fast-forward."""
    destination(run)
    if clean(run) != head or (expected and not ancestor(run.checkout, expected, head)):
        raise GitError("The proposed update is no longer a fast-forward of the verified branch.")
    ref = f"refs/heads/{run.destination_branch}"
    _git(
        run.checkout,
        "push",
        "--no-follow-tags",
        f"--force-with-lease={ref}:{expected or ''}",
        "origin",
        f"{head}:{ref}",
    )


def advance_start(root: Path, previous: str, revision: str) -> None:
    """Only fast-forward. Keep local and ignored content intact before the implementation starts."""
    if not ancestor(root, previous, revision):
        raise GitError("The base was rewritten. Inspect the starting branch before continuing.")
    _git(root, "merge", "--ff-only", "--no-overwrite-ignore", revision)


def remove_alternative(run: Run) -> None:
    """Remove the approved local branch only if its unreleased commit still matches."""
    from wade.git import worktree

    if not run.branch.startswith("wade-alt/") or clean(run) != run.head or not run.head:
        raise GitError("The alternative changed. Inspect the checkout.")
    worktree.remove_worktree(run.root, run.checkout, force=False)
    if any(item.branch == run.branch for item in worktree.list_worktrees(run.root)):
        raise GitError(f"Another checkout uses {run.branch}. Kept the branch.")
    # The unselected option is deliberately unmerged. Its exact head, not a
    # merge assumption or a force-delete by name, was approved for removal.
    _git(run.root, "update-ref", "--no-deref", "-d", f"refs/heads/{run.branch}", run.head)
