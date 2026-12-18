"""Local reminder timing and quiet periods. Only the skill can request a refresh."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from wade.git.activity import committed_here, locate
from wade.models.activity import Location, Registration
from wade.models.daily import Association
from wade.services import associations, personal, status_hints
from wade.utils import safe_state
from wade.utils.filelock import file_lock

Action = Literal["show", "snooze", "ignore", "pause", "resume"]
Reason = Literal["progress", "unlinked", "review", "periodic"]
_PROGRESS = timedelta(hours=2)
_REVIEW = timedelta(minutes=30)
_STARTED = timedelta(hours=4)
_EXPIRY = timedelta(days=7)
_TEXT = {
    "progress": "Work has started but the linked task still appears pending.",
    "unlinked": "There is work on this branch without a linked task.",
    "review": "A PR change may need a task status update.",
    "periodic": "This task was in progress at the last check, over four hours ago.",
}


class Branch(BaseModel):
    """Bounded counters, separate from the activity log and the actual task."""

    linked_at: AwareDatetime | None = None
    initial_head: str | None = None
    first_edit: AwareDatetime | None = None
    paths: set[str] = Field(default_factory=set)
    committed: bool = False
    pr: int | None = None
    action: str | None = None
    pr_at: AwareDatetime | None = None
    source_branch: str | None = None
    reason: Reason | None = None
    mismatch: str | None = None
    shown: dict[str, AwareDatetime] = Field(default_factory=dict)
    ignored: bool = False
    snoozed: AwareDatetime | None = None
    quiet: AwareDatetime | None = None

    def reset(self) -> None:
        self.shown.clear()
        self.ignored = False
        self.snoozed = None


def _folder(common: Path) -> tuple[str, ...]:
    return ("personal", "reminders", associations.project_id(common))


def _paused(common: Path) -> bool:
    return bool(safe_state.read_state_file(Path.home(), _folder(common), "paused"))


def muted(place: Location, now: datetime) -> bool:
    """A branch snooze also silences the general startup briefing."""
    if _paused(place.common_dir):
        return True
    raw = safe_state.read_state_file(
        Path.home(), _folder(place.common_dir), associations.filename(place)
    )
    until = Branch.model_validate_json(raw).quiet if raw else None
    return bool(until and now < until)


@contextmanager
def _state(place: Location, link: Association | None, now: datetime) -> Iterator[Branch]:
    home = Path.home()
    folder, name = _folder(place.common_dir), associations.filename(place)
    with file_lock(home / ".wade" / Path(*folder) / name, create_parent=False):
        raw = safe_state.read_state_file(home, folder, name)
        state = Branch.model_validate_json(raw) if raw else Branch()
        linked = link.linked_at if link else None
        if state.linked_at != linked:
            state = Branch(linked_at=linked, quiet=state.quiet)
        if state.first_edit and now - state.first_edit >= _EXPIRY:
            state.first_edit = None
            state.paths.clear()
            state.committed = False
        yield state
        content = state.model_dump_json().encode()
        if (
            content != raw
            and (raw or state != Branch())
            and not safe_state.atomic_write_state_file(home, folder, name, content)
        ):
            raise ValueError("Could not save this reminder.")


def _reason(
    state: Branch,
    notice: status_hints.Notice | None,
    now: datetime,
    *,
    started: bool,
) -> Reason | None:
    if state.pr_at and (not notice or notice.observed < state.pr_at or notice.pr != state.pr):
        return "review"
    if notice:
        if not notice.visible(now):
            return None
        if notice.pr and notice.mismatch:
            return "review" if now - notice.observed < _EXPIRY else None
        if notice.stage == "in_progress" and now - notice.observed >= _STARTED:
            return "periodic"
        if not notice.mismatch:
            return None
    if (
        started
        or state.committed
        or len(state.paths) >= 5
        or (state.first_edit and now - state.first_edit >= timedelta(minutes=30))
    ):
        return "progress" if notice else "unlinked"
    return None


def _refresh(
    state: Branch, project: Registration, place: Location, link: Association | None, now: datetime
) -> status_hints.Notice | None:
    source = link
    if state.source_branch:
        original = place.model_copy(update={"branch": state.source_branch})
        source = associations.read(original)
        if (
            not source
            or not source.pr
            or source.pr.number != state.pr
            or not source.task
            or not personal.observes(original, personal.exclusions(project))
        ):
            state.pr = state.pr_at = state.source_branch = None
            source = link
    notice = (
        status_hints.latest(place.common_dir, source.task.key) if source and source.task else None
    )
    # A signal before the first verified link is tentative. A fresh task
    # view can show that a maintainer acted on somebody else's PR here.
    if state.pr_at and (
        now - state.pr_at >= _EXPIRY
        or (
            notice
            and notice.observed >= state.pr_at
            and (
                notice.pr == state.pr or not source or not source.pr or source.pr.number != state.pr
            )
            and (not state.source_branch or not notice.mismatch or not notice.visible(now))
        )
    ):
        state.pr = state.pr_at = state.source_branch = None
        if source != link:
            notice = (
                status_hints.latest(place.common_dir, link.task.key) if link and link.task else None
            )
    reason = _reason(state, notice, now, started=bool(link and link.started_at))
    mismatch = notice.mismatch if notice and not state.pr_at else None
    if reason != state.reason or (
        mismatch != state.mismatch and not (reason == "review" and not state.mismatch)
    ):
        state.reset()
    state.reason, state.mismatch = reason, mismatch
    return notice


def _message(reason: Reason, project: Registration, pr: int | None) -> str:
    subject = f"PR #{pr}. " if pr else ""
    check = f"wade today --repo {project.alias}"
    if reason == "unlinked":
        return f"WADE: {_TEXT[reason]} Offer to link it if useful. Do not create a task."
    return (
        f"WADE: {subject}{_TEXT[reason]} Use the WADE skill to check {check} --json. "
        "Offer only a verified move. If already discussed this turn, do not repeat it."
    )


def check(
    project: Registration,
    place: Location,
    session: str,
    now: datetime,
    *,
    paths: tuple[str, ...] = (),
    committed: str | None = None,
    pr: int | None = None,
    action: str | None = None,
    source_branch: str | None = None,
    deliver: bool = True,
) -> str | None:
    if not place.branch:
        return None
    link = associations.read(place)
    task = link.task if link else None
    # The session identifier never leaves the hook. Bound the number of
    # cooldowns even for very long-lived branches.
    key = hashlib.sha256(session.encode()).hexdigest()
    with _state(place, link, now) as state:
        # SessionStart has the actual tip. A first reconciliation can import
        # older history, including a commit inherited from the base branch.
        if place.head:
            state.initial_head = place.head
        baseline = state.initial_head or (link and link.checkout.head)
        if committed:
            # A branch entered mid-session can have no SessionStart or link.
            if committed != baseline and (baseline or committed_here(place.path, committed)):
                state.committed = True
                state.first_edit = state.first_edit or now
            state.initial_head = committed
        if paths:
            state.first_edit = state.first_edit or now
            for path in paths:
                if len(state.paths) >= 5:
                    break
                state.paths.add(hashlib.sha256(path.encode()).hexdigest())
        if pr:
            if (state.pr, state.action) != (pr, action):
                state.reset()
            state.action = action
            state.pr, state.pr_at, state.source_branch = pr, now, source_branch
        started_at = link.started_at if link else None
        notice = _refresh(state, project, place, link, now)
        reason = state.reason
        if not reason or not deliver or state.ignored or _paused(place.common_dir):
            return None
        if state.source_branch and muted(
            place.model_copy(update={"branch": state.source_branch}), now
        ):
            return None
        if state.pr_at and state.shown and not state.source_branch and not (link and link.pr):
            return None  # One refresh request until the provider confirms this branch's PR.
        if state.quiet or state.snoozed:
            if any(until and now < until for until in (state.quiet, state.snoozed)):
                return None
            state.quiet = None
            state.reset()
        elif reason == "progress" and started_at and now - started_at < _PROGRESS:
            # Start itself just offered this decision, before the first edit.
            return None
        delay = {
            "progress": _PROGRESS,
            "unlinked": _PROGRESS,
            "periodic": _STARTED,
            "review": _REVIEW,
        }[reason]
        last = state.shown.get(key)
        if last and now - last < delay:
            return None
        if reason == "unlinked":
            if paths or task:
                return None  # Never probe Git for a tracker on an edit.
            # A managed checkout already has a task, even without a personal link.
            from wade.services.delivery import records

            if not personal.tracker(project) or any(
                run.checkout == place.path and run.branch == place.branch
                for run in records.history(place.common_dir)
            ):
                return None
        state.shown = dict(sorted(state.shown.items(), key=lambda item: item[1])[-15:])
        state.shown[key] = now
        return _message(reason, project, state.pr or (notice.pr if notice else None))


def _until(duration: str, now: datetime) -> datetime:
    if duration == "tomorrow":
        day = now.astimezone().date() + timedelta(days=1)
        return datetime.combine(day, time.min).astimezone(UTC)
    match = re.fullmatch(r"([1-9][0-9]{0,4})(m|h|d)", duration)
    if match:
        minutes = int(match[1]) * {"m": 1, "h": 60, "d": 1440}[match[2]]
        if minutes <= 7 * 1440:
            return now + timedelta(minutes=minutes)
    raise ValueError("Choose 1m to 7d, for example 2h or tomorrow.")


def control(path: Path, action: Action, duration: str | None, *, branch: bool) -> str:
    """Manage reminders here without fetching or changing collection settings."""
    if action != "snooze" and (duration or branch):
        raise ValueError("Use a duration or --branch with reminders snooze.")
    place = locate(path, personal.registry().projects)
    project = personal.registration(place.common_dir) if place else None
    if not place or not project:
        raise ValueError("Run this in a registered checkout.")
    folder = _folder(place.common_dir)
    if action in ("pause", "resume"):
        if not safe_state.atomic_write_state_file(
            Path.home(), folder, "paused", b"1" if action == "pause" else b""
        ):
            raise ValueError("Could not update reminder settings.")
        verb = "paused" if action == "pause" else "resumed"
        return f"Reminders {verb} for {project.alias}. Activity settings unchanged."
    if not place.branch or not personal.observes(place, personal.exclusions(project)):
        raise ValueError("Select a tracked branch first.")
    link = associations.read(place)
    now = datetime.now(UTC)
    with _state(place, link, now) as state:
        _refresh(state, project, place, link, now)
        reason = state.reason
        if action == "show":
            notes = [_TEXT[reason] if reason else "No pending reminder on this branch."]
            if _paused(place.common_dir):
                notes.append("Repository reminders paused.")
            if state.ignored:
                notes.append("Ignored until the situation changes.")
            for label, end in (("Branch", state.quiet), ("Reminder", state.snoozed)):
                if end and now < end:
                    notes.append(f"{label} snoozed until {end.astimezone():%Y-%m-%d %H:%M}.")
            return " ".join(notes)
        if branch:
            state.quiet = _until(duration or "1d", now)
            return f"Branch reminders snoozed until {state.quiet.astimezone():%Y-%m-%d %H:%M}."
        if not reason:
            raise ValueError("No pending reminder here. Use reminders snooze 2h --branch for all.")
        state.reset()
        if action == "ignore":
            state.ignored = True
            return "Ignored this reminder until the situation changes."
        state.snoozed = _until(duration or "1d", now)
        return f"Reminder snoozed until {state.snoozed.astimezone():%Y-%m-%d %H:%M}."
