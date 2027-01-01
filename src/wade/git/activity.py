"""Read local worktree identity and attributable history without contacting a remote."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from wade.git.checkout import _read, checkout_locations
from wade.git.repo import GitError
from wade.models.activity import Evidence, Location, Registration


def locate(directory: Path, projects: tuple[Registration, ...] = ()) -> Location | None:
    """Cheap hook path. Walk to the nearest Git marker, never scan the tree or index."""
    start = directory.resolve()
    for root in (start, *start.parents):
        marker = root / ".git"
        if marker.is_symlink():
            return None
        if marker.is_dir():
            common = gitdir = marker
        elif marker.is_file():
            pointer = marker.read_text().removesuffix("\n")
            if not pointer.startswith("gitdir: "):
                return None
            gitdir = (root / pointer.removeprefix("gitdir: ")).resolve()
            if (gitdir / "commondir").is_file():
                common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
                backlink = (gitdir / (gitdir / "gitdir").read_text().strip()).resolve()
                if backlink != marker or gitdir.parent != common / "worktrees":
                    return None
            elif any(p.root == root and p.common_dir == gitdir for p in projects):
                # Separate Git directories have no backlink. Only trust the
                # exact primary checkout verified at registration.
                common = gitdir
            else:
                return None
        else:
            continue
        ref = (gitdir / "HEAD").read_text().strip()
        if ref.startswith("ref: refs/heads/"):
            return Location(
                common_dir=common, path=root, branch=ref.removeprefix("ref: refs/heads/")
            )
        if re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", ref):
            return Location(common_dir=common, path=root, branch=None, head=ref)
        return None
    return None


def worktree_paths(root: Path, common_dir: Path) -> list[Path]:
    """Only return worktrees of the registered repository, even after a move."""
    if checkout_locations(root) != (root, common_dir):
        raise GitError("Registered checkout has changed. Check its location.")
    records = _read(root, "worktree", "list", "--porcelain", "-z")
    paths = [
        Path(item[9:]).resolve() for item in records.split("\0") if item.startswith("worktree ")
    ]
    # The first record can name the metadata directory. Use the verified path.
    return [root, *paths[1:]]


def branch_times(place: Location) -> list[tuple[datetime, datetime]]:
    """When this checkout was on its branch, newest first, as far back as Git's own log goes."""
    try:
        log = _read(
            place.path,
            "reflog",
            "show",
            "--no-show-signature",
            "--date=unix",
            "-z",
            "--format=%gd %gs",
            "HEAD",
            "--",
        )
    except GitError:
        return []
    times = []
    here, until = True, datetime.max.replace(tzinfo=UTC)
    began = None
    for entry in filter(None, log.split("\0")):
        moment, _, event = entry.partition(" ")
        began = datetime.fromtimestamp(int(moment.removeprefix("HEAD@{").removesuffix("}")), UTC)
        moved = re.fullmatch(r"checkout: moving from (\S+) to (\S+)", event)
        if moved and moved[1] != moved[2]:
            if here:
                times.append((began, until))
            here, until = moved[1] == place.branch, began
    if here and began:
        times.append((began, until))
    return times


def committed_here(root: Path, tip: str) -> bool:
    """Distinguish a commit from switching to a branch that already had this tip."""
    try:
        entry = _read(root, "reflog", "show", "-1", "--format=%H%x00%gs", "HEAD", "--")
    except GitError:
        return False
    return entry.startswith((tip + "\0commit:", tip + "\0commit ("))


def local_history(
    location: Location, since: datetime, *, local_branches: bool = False
) -> list[Evidence]:
    """Use Git's original commit times and require the local author's or committer's email."""
    root = location.path
    email = _read(root, "config", "--get", "user.email", optional=True).strip().casefold()
    if not email:
        raise GitError("Set Git user.email to attribute local commits.")
    revision = _read(root, "rev-parse", "--verify", "--quiet", "HEAD", optional=True).strip()
    if not revision:
        return []
    history = _read(
        root,
        "log",
        "--no-show-signature",
        "--no-merges",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--name-only",
        "-z",
        "--format=%x00%H%x00%ct%x00%ae%x00%ce",
        f"--since=@{int(since.timestamp())}",
        *(("--branches",) if local_branches else ()),
        revision,
        "--",
    )
    events = []
    # The leading NUL on the next header follows the previous record terminator.
    for record in history.removeprefix("\0").split("\0\0"):
        fields = record.split("\0", 4)
        if len(fields) != 5:
            continue  # No paths, including empty scaffold commits.
        sha, when, author, committer, names = fields
        if email not in (author.casefold(), committer.casefold()):
            continue
        paths = names.removeprefix("\n").removesuffix("\0").split("\0")
        if paths and paths[0]:
            events.append(
                Evidence(
                    at=datetime.fromtimestamp(int(when), UTC),
                    kind="commit",
                    source="git",
                    location=location.model_copy(update={"head": sha}),
                    paths=tuple(paths),
                )
            )
    return events
