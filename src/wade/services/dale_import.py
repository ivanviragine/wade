"""Import a reviewed selection of local DALE history without running DALE or a tracker."""

from __future__ import annotations

import json
import shlex
from collections.abc import Iterator
from datetime import UTC, date, datetime, time
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from wade.git.activity import local_history, worktree_paths
from wade.git.checkout import snapshot
from wade.git.delivery_work import ancestor
from wade.git.repo import GitError
from wade.models.activity import DaleOrigin, Evidence, Exclusions, Location, ReportFormat
from wade.models.continuity import ChangedPath, Checkout, Checkpoint, Snapshot
from wade.models.dale import Entry, Event, Handoff, Preview, Settings
from wade.services import activity, approval, continuity, personal
from wade.utils.filelock import file_lock
from wade.utils.gitref import is_valid_git_ref
from wade.utils.safe_state import MAX_STATE_FILE_BYTES

_EXCLUDED = "Excluded by DALE or WADE"
_INVALID = "Malformed or unsupported record"
_UNKNOWN = "Unavailable or mismatched checkout"
_DUPLICATE = "Duplicate observation"
_UNLINKED = "Task reference left unlinked. Verify the ID with wade link."


class _Place(BaseModel):
    root: Path
    checkout: Checkout
    rules: Exclusions
    folders: tuple[Path, ...]
    repositories: frozenset[str]
    clickup_restricted: bool

    def path(self, file: Path) -> str | None:
        base = self.checkout.path
        absolute = base / file
        if ".." in absolute.parts:
            return None
        physical = absolute.resolve()
        if (
            physical == base
            or not physical.is_relative_to(base)
            or any(absolute.is_relative_to(f) or physical.is_relative_to(f) for f in self.folders)
        ):
            return None
        # Editors may open the checkout through a symlink. Keep the in-tree spelling
        # for exclusions when possible, otherwise use the verified physical path.
        path = absolute if absolute.is_relative_to(base) else physical
        relative = path.relative_to(base).as_posix()
        if personal.included(relative, self.rules) and personal.included(
            physical.relative_to(base).as_posix(), self.rules
        ):
            return relative
        return None

    def accepts(self, item: Entry) -> bool:
        task = item.task
        if not task:
            return True
        if task.provider == "clickup":
            # DALE folds IDs and has no verified workspace, alias or list in these records.
            return not (self.clickup_restricted or self.rules.tasks or self.rules.lists)
        if task.provider == "markdown":
            filename = task.key.rpartition("#")[0]
            return bool(filename and self.path(Path(filename)) and not self.rules.tasks)
        repository, _, number = task.key.rpartition("#")
        return bool(
            number
            and number not in self.rules.tasks
            and repository.lower() not in self.repositories
        )


def _object(path: Path) -> dict[str, object]:
    if path.is_symlink():
        raise ValueError("Expected a regular DALE file.")
    if not path.exists():
        return {}
    if not path.is_file():
        raise ValueError("Expected a regular DALE file.")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("Expected a DALE object.")
    return value


def _places(preview: Preview, global_settings: Settings, folder: Path) -> dict[Path, _Place]:
    result: dict[Path, _Place] = {}
    state = personal.registry()
    for alias in preview.projects:
        project = personal.by_alias(alias, state)
        try:
            rules = personal.exclusions(project)
            roots = worktree_paths(project.root, project.common_dir)
            primary = Settings.model_validate(_object(project.root / ".dale.json"))
        except (OSError, ValueError, GitError):
            preview.note("Cannot verify repository or exclusions")
            continue
        for root in roots:
            try:
                current = snapshot(root).checkout
                if current.path != root or current.common_dir != project.common_dir:
                    preview.note(_UNKNOWN)
                    continue
                layers = [(folder, global_settings), (project.root, primary)]
                if root != project.root:
                    # Project-relative filters follow registered work into linked checkouts.
                    layers.append((root, primary))
                    layers.append((root, Settings.model_validate(_object(root / ".dale.json"))))
                folders = tuple(
                    (base / Path(p).expanduser()).resolve()
                    for base, cfg in layers
                    for p in cfg.exclusions.folders
                )
                repos = frozenset(
                    r.strip().lower() for _, cfg in layers for r in cfg.exclusions.repositories
                )
                slug = (current.repository or "").partition("/")[2]
                if (
                    any(not cfg.enabled for _, cfg in layers)
                    or slug in repos
                    or any((cfg.repository or "").strip().lower() in repos for _, cfg in layers)
                    or any(
                        root.is_relative_to(p) or project.root.is_relative_to(p) for p in folders
                    )
                ):
                    preview.note(_EXCLUDED)
                    continue
                result[root] = _Place(
                    root=project.root,
                    checkout=current,
                    rules=rules,
                    folders=folders,
                    repositories=repos,
                    clickup_restricted=any(
                        cfg.exclusions.tasks or cfg.exclusions.lists for _, cfg in layers
                    ),
                )
            except (OSError, ValueError, GitError, RuntimeError):
                preview.note("Cannot verify checkout or exclusions")
    return result


def _read(folder: Path, preview: Preview) -> Iterator[Event | Handoff]:
    # UTC shards can overlap two reporting dates. Filter individual records in local time.
    directory = folder / "activity"
    if directory.is_symlink():
        raise ValueError("A linked DALE activity folder is not supported.")
    for path in sorted(directory.glob("????-??-??.jsonl")):
        try:
            day = date.fromisoformat(path.stem)
            if (
                not preview.since.toordinal() - 1
                <= day.toordinal()
                <= preview.until.toordinal() + 1
            ):
                continue
            if path.is_symlink() or not path.is_file():
                raise ValueError
            with path.open("rb") as stream:
                for line in stream:
                    try:
                        event = Event.model_validate_json(line)
                        if datetime.fromtimestamp(event.ts / 1000, UTC).date() != day:
                            raise ValueError
                        yield event
                    except (ValueError, OverflowError, OSError):
                        preview.note(_INVALID)
        except (ValueError, OSError):
            preview.note("Unreadable activity shard")
    try:
        store = _object(folder / "handoffs.json")
        rows = store.get("snapshots")
        if not store:
            return
        if store.get("schemaVersion") != 1 or not isinstance(rows, dict):
            raise ValueError
    except (OSError, ValueError):
        preview.note("Unreadable or unsupported handoff file")
        return
    for raw in rows.values():
        try:
            yield Handoff.model_validate(raw)
        except ValueError:
            preview.note(_INVALID)


def _checkpoint(item: Handoff, place: _Place, at: datetime, preview: Preview) -> None:
    live = place.checkout
    if (
        not item.branch
        or live.branch != item.branch
        or not live.head
        or not ancestor(live.path, item.head, live.head)
    ):
        preview.note(_UNKNOWN)
        return
    if continuity.checkpoint_present(live) or any(
        c.snapshot.checkout.path == live.path for c in preview.checkpoints
    ):
        preview.note("Existing checkpoint preserved")
        return
    if continuity.has_work_link(live):
        # Resume overlays links, which could misattribute an unrelated handoff.
        preview.note("Skipped handoff on an already linked checkout")
        return
    changes: dict[str, str] = {}
    omitted = 0
    for bucket, group in (item.dirty or {}).items():
        omitted += max(0, group.count - len(group.paths))
        for name in group.paths:
            if path := place.path(Path(name)):
                # DALE records staging buckets, not Git's added/modified/deleted flags.
                changes[path] = "staged + unstaged" if path in changes else bucket
            else:
                preview.note(_EXCLUDED)
    saved = Checkpoint(
        imported_from="dale",
        saved_at=at,
        next_action=item.next_step,
        snapshot=Snapshot(
            checkout=live.model_copy(update={"head": item.head}),
            changes=tuple(ChangedPath(path=p, status=s) for p, s in changes.items()),
            omitted_paths=omitted,
        ),
    )
    if len(saved.model_dump_json().encode()) > MAX_STATE_FILE_BYTES:
        preview.note("Handoff too large")
        return
    preview.checkpoints.append(saved)
    if item.task:
        preview.note(_UNLINKED)


def _observation(
    item: Event,
    place: _Place,
    at: datetime,
    location: Location,
    history: dict[Path, dict[str | None, Evidence]],
    since: date,
) -> Evidence | None:
    origin = DaleOrigin(
        id=item.id,
        kind=item.kind,
        source=item.source,
        tool=item.tool if item.tool in ("codex", "claude", "cursor") else None,
        outcome=item.evidence.outcome if item.kind == "test-run" else None,
    )
    paths: tuple[str, ...] = ()
    pr = None
    repo = (place.checkout.repository or "").partition("/")[2]
    if item.repository and item.repository.lower() != repo:
        raise ValueError
    if item.kind == "file-edit":
        if not item.evidence.path:
            raise ValueError
        path = place.path(item.evidence.path)
        if not path:
            return None
        paths = (path,)
    elif item.kind == "commit":
        if not item.entity or item.entity.type != "commit" or not item.entity.sha:
            raise ValueError
        if location.path not in history:
            start = datetime.combine(since, time.min).astimezone(UTC)
            # The developer may have switched branches since DALE observed the commit.
            # Cache failed probes as well, so a missing Git identity costs a single read.
            history[location.path] = {}
            history[location.path] = {
                e.location.head: e for e in local_history(location, start, local_branches=True)
            }
        # Only credit a commit Git independently attributes to the developer.
        found = history[location.path].get(item.entity.sha)
        if not found or found.at != at:
            raise GitError("Unverified commit")
        if any(not place.path(Path(p)) for p in found.paths):
            return None
        return activity.visible_event(
            found.model_copy(
                update={
                    "source": "dale",
                    "dale": origin,
                    "location": location.model_copy(update={"head": item.entity.sha}),
                }
            ),
            place.rules,
        )
    elif item.kind.startswith(("pr-", "review-", "ci-")):
        if (
            not item.entity
            or item.entity.type != "pull-request"
            or not item.entity.number
            or not repo
            or (item.entity.repository or "").lower() != repo
        ):
            raise ValueError
        pr = item.entity.number
    return Evidence(
        kind="history", at=at, source="dale", dale=origin, location=location, paths=paths, pr=pr
    )


def inspect(folder: Path, aliases: tuple[str, ...], since: date, until: date) -> Preview:
    if since > until:
        raise ValueError("The start date must be on or before the end date.")
    state = personal.registry()
    names = tuple(dict.fromkeys(aliases)) or tuple(p.alias for p in state.projects)
    if not names:
        raise ValueError("Register a checkout with wade repo add first.")
    if not folder.is_dir():
        raise ValueError("No DALE folder found. Use --source to select one.")
    preview = Preview(projects=names, since=since, until=until)
    try:
        config = _object(folder / "config.json")
        settings = Settings.model_validate(config)
    except (OSError, ValueError):
        raise ValueError("Cannot verify DALE machine exclusions. Check config.json.") from None
    places = _places(preview, settings, folder)
    options = config.get("standup")
    if places and isinstance(options, dict) and options.get("format") and not state.standup_format:
        try:
            preview.standup_format = TypeAdapter(ReportFormat).validate_python(options["format"])
        except ValueError:
            preview.note("Unsupported standup format")
    if "calendar" in config:
        preview.note("Calendar omitted. Connect it separately.")
    seen: set[tuple[Path, str]] = set()
    history: dict[Path, dict[str | None, Evidence]] = {}
    for item in _read(folder, preview):
        try:
            at = datetime.fromtimestamp(
                (item.ts if isinstance(item, Event) else item.at) / 1000, UTC
            )
            if not since <= at.astimezone().date() <= until:
                continue
            root = item.worktree or item.repo
            place = places.get(root)
            if (
                not place
                or item.repo not in (root, place.root)
                or (item.branch is not None and not is_valid_git_ref(item.branch))
                or (item.branch is None and not (isinstance(item, Event) and item.kind == "commit"))
            ):
                preview.note(_UNKNOWN)
                continue
            location = Location(path=root, common_dir=place.checkout.common_dir, branch=item.branch)
            # DALE sync leaves historical branches unknown. Never infer one from HEAD.
            if not place.accepts(item) or not personal.observes(location, place.rules):
                preview.note(_EXCLUDED)
                continue
            if isinstance(item, Handoff):
                _checkpoint(item, place, at, preview)
                continue
            event = _observation(item, place, at, location, history, since)
            if not event:
                preview.note(_EXCLUDED)
                continue
            key = (
                location.common_dir,
                (event.location.head if event.kind == "commit" else None) or item.id,
            )
            if key in seen or not activity.record(event, dry_run=True):
                preview.note(_DUPLICATE)
                continue
            seen.add(key)
            preview.events.append(event)
            if item.task:
                preview.note(_UNLINKED)
        except GitError:
            preview.note("Cannot verify Git history. Check the local branches and Git identity.")
        except (OSError, ValueError, RuntimeError, OverflowError):
            preview.note(_INVALID)
    return preview


def apply(folder: Path, preview: Preview) -> bool:
    if not preview.changes:
        return False
    args = [
        "wade",
        "import",
        "dale",
        "--source",
        str(folder),
        "--from",
        str(preview.since),
        "--to",
        str(preview.until),
    ]
    for name in preview.projects:
        args.extend(["--repo", name])
    if not approval.confirm_action(
        "Import the selected DALE history and settings?", shlex.join([*args, "--apply"])
    ):
        return False
    with file_lock(Path.home() / ".wade/personal" / personal.REGISTRY, create_parent=False):
        if preview != inspect(folder, preview.projects, preview.since, preview.until):
            raise ValueError("The import changed during confirmation. Review a fresh preview.")
        for event in preview.events:
            activity.record(event)
        for saved in preview.checkpoints:
            continuity.import_checkpoint(saved)
        if preview.standup_format:
            personal.save_registry(
                personal.registry().model_copy(update={"standup_format": preview.standup_format})
            )
    return True
