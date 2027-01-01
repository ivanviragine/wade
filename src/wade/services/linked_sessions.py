"""Find the AI sessions behind a task, and open one again with its own tool.

Each tool keeps its sessions by folder. A session in a task's own folder belongs to the task
when it began while the folder was on the task's branch. Everyone's work meets in the primary
checkout. There a session counts only when WADE started it, or when the activity hooks saw it
on the same branch.
"""

from __future__ import annotations

import shlex
import shutil
import sqlite3
import sys
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from crossby.ai_tools.base import AbstractAITool
from crossby.handoff.models import SessionRef
from crossby.models.ai import AIToolID
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.git.activity import branch_times, locate
from wade.models.activity import Evidence, Location, Registration
from wade.models.cockpit import Overview
from wade.models.cockpit_launch import Ready
from wade.models.continuity import TaskKey
from wade.models.daily import LocalWork
from wade.models.job import Fact, JobRequest
from wade.models.linked_session import (
    REQUEST,
    LinkedSession,
    ReadSessions,
    Sessions,
    SessionTarget,
)
from wade.models.run import Attempt
from wade.services import (
    activity,
    associations,
    cockpit,
    cockpit_actions,
    daily_views,
    delivery_preview,
    jobs,
    personal,
)
from wade.services.delivery import records, terminal
from wade.services.delivery.records import DeliveryError

_MOST = 20
_SLACK = timedelta(seconds=10)  # A tool names its session a moment before or after the launch.
_KNOWN = timedelta(days=30)  # How far back to read activity for the primary checkout.
_GONE = "This session changed or is no longer on this computer. Refresh this work."


def respond(view: Overview | None, body: bytes) -> Sessions | Ready:
    try:
        request = REQUEST.validate_json(body)
    except ValidationError:
        raise ConfigError("Refresh this page and try again.") from None
    if view is None:
        raise ConfigError("Refresh this work first.")
    project, work, row = cockpit.listed_checkout(
        view, request.project, request.folder, request.branch
    )
    key = work.task.key if work.task else None
    found, unread = _linked(project, row, key)
    if isinstance(request, ReadSessions):
        return Sessions(found=found[:_MOST], more=max(0, len(found) - _MOST), unread=unread)
    session = next((s for s in found if (s.tool, s.id) == (request.tool, request.session)), None)
    if not session or not session.command:
        raise ConfigError(_GONE)
    own = work.only(project.alias) if work.parts else work
    return Ready(
        request=JobRequest(
            kind="session",
            registration=project,
            run_id=row.delivery.run_id if row.delivery else None,
            task=key,
            custom_id=work.task.custom_id if work.task else None,
            list_id=work.task.list_id if work.task else None,
            session=SessionTarget(
                tool=session.tool,
                id=session.id,
                folder=Path(session.folder),
                branch=_branch(project, Path(session.folder)),
            ),
        ),
        label="Continue session",
        subject=daily_views.subject(own),
        work=cockpit_actions.address(work),
        command=session.command,
    )


def _linked(
    project: Registration, row: LocalWork, key: TaskKey | None
) -> tuple[tuple[LinkedSession, ...], tuple[AIToolID, ...]]:
    place = row.location
    attempts = [
        attempt
        for run in records.history(project.common_dir)
        if run.checkout == place.path and run.branch == place.branch
        for attempt in run.attempts
    ]
    found: dict[tuple[AIToolID, str], LinkedSession] = {}
    unread: set[AIToolID] = set()
    times = [] if place.path == project.root else branch_times(place)
    unsure = []
    for ref in _saved(place.path, unread):
        stage = _stage(ref, attempts)
        if stage or any(start <= _aware(ref.started_at) < end for start, end in times):
            _add(found, ref, place.path, stage)
        else:
            unsure.append(ref)
    seen = _observed(project, place, unsure)
    for ref in unsure:
        if _seen(ref, seen):
            _add(found, ref, place.path, None)
    for plan in records.plans(project.common_dir) if key else ():
        if key not in delivery_preview.plan_links(plan) or not plan.checkout.is_dir():
            continue
        for ref in _saved(plan.checkout, unread):
            if stage := _stage(ref, plan.attempts):
                _add(found, ref, plan.checkout, stage)
    newest = sorted(found.values(), key=lambda session: session.started, reverse=True)
    return tuple(newest), tuple(sorted(unread))


def _saved(folder: Path, unread: set[AIToolID]) -> Iterator[SessionRef]:
    for tool in AbstractAITool.available_tools():
        try:
            yield from AbstractAITool.get(tool).locate_sessions(folder)
        except NotImplementedError:
            continue  # It keeps no sessions that another program can find.
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            unread.add(tool)


def _add(
    found: dict[tuple[AIToolID, str], LinkedSession],
    ref: SessionRef,
    folder: Path,
    stage: str | None,
) -> None:
    if ref.tool_id == AIToolID.CLAUDE and ref.session_id.startswith("agent-"):
        return  # The transcript of a subagent. Claude Code cannot open it on its own.
    command = resume_command(ref.tool_id, ref.session_id)
    try:
        session = LinkedSession(
            tool=ref.tool_id,
            id=ref.session_id,
            stage=stage,
            started=_aware(ref.started_at),
            folder=str(folder),
            command=f"cd -- {shlex.quote(str(folder))} && {shlex.join(command)}"
            if command
            else None,
            opens=bool(command and shutil.which(command[0])),
        )
    except ValidationError:
        return  # A file name that no tool would accept as a session.
    found.setdefault((session.tool, session.id), session)


def resume_command(tool: AIToolID, session: str) -> list[str] | None:
    """Use the saved session's permissions. The caller sets the checkout as cwd."""
    command = AbstractAITool.get(tool).build_resume_command(session)
    return command if command and command[0] else None


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _stage(ref: SessionRef, attempts: Iterable[Attempt]) -> str | None:
    """What WADE was doing when this tool opened the session."""
    started = _aware(ref.started_at)
    fits = [
        attempt
        for attempt in attempts
        if attempt.participant
        and attempt.participant.tool == ref.tool_id
        and attempt.started - _SLACK <= started <= (attempt.finished or datetime.now(UTC))
    ]
    # Stages can follow each other within seconds. The closest launch is the session's own.
    nearest = min(fits, key=lambda attempt: abs(attempt.started - started), default=None)
    return nearest.stage if nearest else None


def _observed(project: Registration, place: Location, refs: Iterable[SessionRef]) -> list[Evidence]:
    """What the hooks recorded on this branch since the oldest of these sessions began."""
    starts = [_aware(ref.started_at) - _SLACK for ref in refs]
    if not starts:
        return []
    since = max(min(starts), datetime.now(UTC) - _KNOWN)
    return [
        event
        for event in activity.history(project, since, notices=[])
        if (event.location.path, event.location.branch) == (place.path, place.branch)
    ]


def _seen(ref: SessionRef, events: Iterable[Evidence]) -> bool:
    """Whether the hooks saw this tool here while the session was in use."""
    try:
        last = datetime.fromtimestamp(ref.path.stat().st_mtime, UTC)
    except OSError:
        return False
    first = _aware(ref.started_at) - _SLACK
    return any(e.source == ref.tool_id and first <= e.at <= last + _SLACK for e in events)


def _branch(project: Registration, folder: Path) -> str | None:
    place = locate(folder, (project,))
    if not place or place.path != folder or place.common_dir != project.common_dir:
        raise ConfigError(_GONE)
    return place.branch


def perform(target: JobRequest) -> str:
    """Runs in the job. The click is the approval, and the tool keeps its own permissions."""
    wanted, project = target.session, target.registration
    assert wanted
    cockpit_actions.verify_registration(project)
    if wanted.branch:
        jobs.on_branch(wanted.branch)  # Exclusions apply before anything opens.
    verify(target)
    name = AbstractAITool.get(wanted.tool).capabilities().display_name
    jobs.show(
        (
            Fact(label="AI tool", value=name),
            Fact(label="Session", value=wanted.id),
            Fact(label="Folder", value=str(wanted.folder)),
            Fact(
                label="Access",
                value="The tool keeps its own permissions. WADE does not check what it changes.",
            ),
        )
    )
    job = jobs.current()
    assert job
    child = [sys.executable, "-I", "-m", "wade.services.session_child"]
    code = terminal.converse([*child, str(project.common_dir), job.id], wanted.folder)
    if code not in (0, 130):
        raise DeliveryError(f"{name} exited with code {code}. The session is still saved.")
    return "Session closed. Its changes stay in this checkout."


def verify(target: JobRequest) -> None:
    """The folder, its rules and the session can all change after the page showed them."""
    wanted, project = target.session, target.registration
    assert wanted
    place = locate(wanted.folder, (project,))
    rules = personal.exclusions(project)
    if (
        not place
        or place.path != wanted.folder
        or place.common_dir != project.common_dir
        or place.branch != wanted.branch
        or not personal.observes(place, rules)
        or (
            target.task
            and not associations.allowed(target.task, target.custom_id, target.list_id, rules)
        )
    ):
        raise DeliveryError(_GONE)
    busy = {run.checkout for run in records.history(project.common_dir) if records.busy(run)}
    busy |= {p.checkout for p in records.plans(project.common_dir) if records.controller_alive(p)}
    if wanted.folder in busy:
        raise DeliveryError("WADE is working in this folder. Finish or stop that first.")
    if not AbstractAITool.get(wanted.tool).locate_session(wanted.folder, wanted.id):
        raise DeliveryError(_GONE)
