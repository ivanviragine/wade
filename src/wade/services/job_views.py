"""What the browser and `wade jobs` may see and ask of a running action."""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from functools import lru_cache, reduce
from pathlib import Path
from typing import NamedTuple

from wade.models.activity import Exclusions, Registration
from wade.models.cockpit import JobAnswer, JobCommand, JobList, JobView, Outcome
from wade.models.cockpit_ask import AskOperation
from wade.models.cockpit_calendar import CalendarOperation
from wade.models.cockpit_projects import AddOperation
from wade.models.cockpit_settings import GuideSetup, SetupOperation
from wade.models.continuity import TaskKey
from wade.models.job import Job, JobRequest, PlanOperation, Question, TaskOperation
from wade.models.repo_groups import Scope
from wade.models.run import Run
from wade.services import (
    associations,
    cockpit_settings,
    delivery_preview,
    jobs,
    personal,
    preferences,
    project_setup,
    repo_groups,
)
from wade.services.delivery import handoff, plan_input, records, steps
from wade.services.delivery.records import DeliveryError
from wade.utils.terminal_output import last_output

_SHOWN = 20  # Older results stay in the delivery history.
_FRESH = 5  # Seconds before a fetched exclusion applies to running actions.
# A working AI tool redraws its screen all the time. One that waits for a person does not.
_QUIET = timedelta(minutes=10)


def _projects(scope: Scope | str | None) -> list[tuple[Path, Registration | None]]:
    """Registered repositories, plus the checkout being set up, whatever ID the browser sends."""
    selected = repo_groups.covered(scope)
    places: list[tuple[Path, Registration | None]] = [(p.common_dir, p) for p in selected]
    here = None if scope else cockpit_settings.opened()
    if here and all(common != here[1] for common, _ in places):
        places.append((here[1], None))
    return places


def _histories(scope: Scope | str | None) -> Iterator[tuple[Registration | None, list[Job]]]:
    mine = jobs.history([Path.home()])
    # The calendar is the same on every page, even on one whose repository has left the registry.
    # It belongs to no project, so there it could only hide that a project is gone or empty.
    grouped = isinstance(scope, Scope) and scope.project is not None
    calendar = [j for j in mine if isinstance(j.request, CalendarOperation) and not grouped]
    try:
        places = _projects(scope)
    except personal.PersonalError:
        if scope is not None or not calendar or personal.ASK_REGISTRY_ENV in os.environ:
            raise
        yield None, calendar
        return
    for common, project in places:
        yield project, jobs.history([common])
    # Conversations are personal. A narrower view shows only the conversations about its work.
    if scope:
        shown = {common for common, _ in places}
        about = [job for job in mine if (read := jobs.reads(job)) and read <= shown]
        mine = [*calendar, *about]
    yield None, mine


def _rules(project: Registration | None) -> Exclusions | None:
    if not project:
        return None
    try:
        return personal.exclusions(project)
    except personal.PersonalError:
        return None  # Unverified filters hide the details, as they do in Today.


class _Plan(NamedTuple):
    ticket: str
    tasks: tuple[tuple[TaskKey, str | None], ...]  # Including those created moments ago.
    list_id: str | None  # Where WADE creates them.
    bases: tuple[str, ...]
    exclude: Exclusions  # From the base, when the plan began.
    tool: str | None  # Who plans.


@lru_cache(maxsize=128)
def _parsed(common: Path, plan_id: str, stamp: tuple[int, int]) -> _Plan | None:
    plan = records.plan(common, plan_id)
    if not plan:
        return None
    return _Plan(
        ticket=plan.ticket,
        tasks=tuple(delivery_preview.plan_links(plan).items()),
        list_id=plan.target.config.provider.settings.get("list_id"),
        bases=tuple(delivery_preview.plan_bases(plan)),
        exclude=plan.target.config.exclude or Exclusions(),
        tool=plan.recipe.planner.tool if plan.recipe.planner else None,
    )


@lru_cache(maxsize=64)
def _on_base(root: Path, common: Path, base: str, moment: int) -> Exclusions:
    """Reading a base runs Git several times. A page that asks every second shares one read."""
    try:
        return project_setup.target_exclusions(root, common, base, offline=True)
    except project_setup.SETUP_ERRORS:
        # A base that nobody fetched here. The action reads it online before each step.
        return Exclusions()


def _on_bases(job: Job, plan: _Plan, rules: Exclusions) -> Exclusions:
    """Every base that a split plan uses can exclude its work, as on the plan's own page."""
    if isinstance(job.request, SetupOperation | AskOperation | CalendarOperation | AddOperation):
        return rules
    root, moment = job.request.registration.root, int(time.monotonic() // _FRESH)
    found = (_on_base(root, job.common, base, moment) for base in plan.bases)
    return reduce(personal.combine, found, personal.combine(rules, plan.exclude))


def _plan_id(job: Job) -> str | None:
    target = job.request
    return job.plan_id or (target.plan_id if isinstance(target, PlanOperation) else None)


def _plan(job: Job) -> _Plan | None:
    """Pages ask every second. Parse a plan of several megabytes only after it changes."""
    plan_id = _plan_id(job)
    stamp = records.plan_stamp(job.common, plan_id) if plan_id else None
    return _parsed(job.common, plan_id, stamp) if plan_id and stamp else None


def _withheld(job: Job, rules: Exclusions | None) -> bool:
    """An exclusion added while an action runs applies to it at once."""
    target = job.request
    if isinstance(target, SetupOperation | AskOperation | CalendarOperation | AddOperation):
        return False  # None of them names any work to exclude.
    if rules is None or any(fnmatchcase(job.branch or "", glob) for glob in rules.branches):
        return True
    try:
        plan = _plan(job)
        if plan:
            rules = _on_bases(job, plan, rules)
        if not (rules.tasks or rules.lists):
            return False
        tasks = {key: (alias, plan.list_id) for key, alias in plan.tasks} if plan else {}
        if job.created_task:
            tasks[job.created_task] = (job.created_custom_id, job.created_list)
        if target.task:
            tasks[target.task] = (target.custom_id, target.list_id)
        return any(
            not associations.allowed(key, *known, rules)
            # Today can learn that a ClickUp task moved to an excluded list after the launch.
            or associations.withheld(job.common, key)
            for key, known in tasks.items()
        )
    except (associations.AssociationError, DeliveryError):
        return True


def _about(job: Job, known: dict[Path, str]) -> tuple[str, ...] | None:
    """By their names now. The record keeps the one that a repository had when it began."""
    target = job.request
    if isinstance(target, CalendarOperation | AddOperation) or (
        isinstance(target, AskOperation) and target.save
    ):
        return ()  # A setting of this computer.
    folders = jobs.reads(job) if isinstance(target, AskOperation) else (job.common,)
    # Another repository can have the alias of one that has left. Then only the whole page has it.
    if not folders or not known.keys() >= set(folders):
        return None
    return tuple(sorted(known[path] for path in folders))


def _hidden(job: Job, live: bool, about: tuple[str, ...] | None) -> JobView:
    """Enough to stop it, and nothing about the work."""
    return JobView(
        id=job.id,
        project=job.project,
        projects=about,
        label="Running action",  # The original names its task or PR.
        subject="Excluded work",
        created=job.created,
        updated=job.updated,
        live=live,
        state="working" if live else "interrupted",
        question=None,
        facts=(),
        message="This repository now excludes this work."
        + (" Stop it or change the exclusion." if live else ""),
        run_id=None,
        plan=None,
        task=None,
        applied=False,
        unfinished=False,
        phase=None,
        branch=None,
        pr=None,
        terminal=None,
        can_finish=False,
        ready=False,
        work="",
        steps=(),
    )


def _run(job: Job) -> Run | None:
    if not job.run_id:
        return None
    try:
        run = records.load(job.common, job.run_id)
    except DeliveryError:
        return None
    return run if run.job == job.id and records.controller_alive(run) else None


def _decision(run: Run | None) -> Question | None:
    """A delivery decision lives in its run, so `wade resume` can answer it too."""
    if not run or run.phase != "decision" or not run.reply or not run.reply.question:
        return None
    asked = run.reply.question
    identity = hashlib.sha256(f"{run.ticket}\n{asked.evidence}\n{asked.description}".encode())
    return Question(
        id=identity.hexdigest()[:32],
        kind="confirm",
        text=asked.description,
        notes=(run.reply.message,) if run.reply.message != asked.description else (),
    )


_WITHOUT_AI = ("merge", "cleanup", "review", "ask")  # WADE or GitHub does these.


def _tool(job: Job, run: Run | None) -> str | None:
    """Whose session it is. For display only."""
    target = job.request
    if isinstance(target, AskOperation):
        return target.choice.tool
    if isinstance(target, SetupOperation):
        guide = target.request
        return guide.choice.tool if isinstance(guide, GuideSetup) else None
    if isinstance(target, JobRequest) and target.session:
        return target.session.tool
    if run:
        busy = (a.participant for a in reversed(run.attempts) if a.outcome == "running")
        if person := next(filter(None, busy), None):
            return person.tool
        alone = isinstance(target, JobRequest) and target.kind in _WITHOUT_AI
        return None if alone else run.preview.recipe.writer.tool
    try:
        plan = _plan(job)
    except DeliveryError:
        plan = None
    if plan and plan.tool:
        return plan.tool
    return next((s.tools[0] for s in job.stages if s.key == "write" and s.tools), None)


def _planned(job: Job) -> bool:
    try:
        plan = _plan(job)
    except DeliveryError:
        return False
    return plan is not None and plan_input.submitted(job.common, plan.ticket)


def _view(job: Job, live: bool, about: tuple[str, ...] | None, *, full: bool) -> JobView:
    run = _run(job) if live else None
    question = (job.question or _decision(run)) if live else None
    terminal = job.terminal if live else None
    sign_in = job.sign_in if live else None
    message = job.message
    # Once the writer opens, the plan no longer changes what this page shows.
    planned = terminal is not None and not (run and run.writer) and _planned(job)
    drafted = bool(
        terminal
        and isinstance(job.request, SetupOperation)
        and isinstance(job.request.request, GuideSetup)
        and preferences.guided_preview(job.common, job.id)
    )
    if drafted:
        message = "Draft received. Finish the session to review it before saving."
    elif planned:
        message = "Plan received. Finish the session so WADE can review it."
    elif run and not question:
        message = run.next_action or (run.reply.message if run.reply else "")
    elif not live and not job.ended:
        message = "This action stopped unexpectedly. Work preserved. Resume it from the task."
    ready = (
        drafted
        or planned
        or bool(terminal and run and run.phase == "published" and records.alive(run.writer))
    )
    wrote = None
    if terminal and not (question or sign_in or ready):
        wrote = last_output(terminal.pid, terminal.id)
    launch = None
    if (question and question.kind == "confirm" and job.launch == "pending") or (
        not live and job.state == "done" and job.launch == "declined"
    ):
        launch = job.launch
    source = job.request.source if isinstance(job.request, JobRequest) else None
    ask = job.request if isinstance(job.request, AskOperation) else None
    return JobView(
        id=job.id,
        project=about[0] if job.common != Path.home() and about else job.project,
        projects=about,
        conversation=bool(ask and not ask.save),
        approved_registry=ask.registered if ask and ask.scope is None and not ask.save else None,
        label=job.label,
        subject=job.subject,
        work=job.work,
        adopting_pull=job.adopted_pull or (source.pull if source else None),
        created=job.created,
        updated=job.updated,
        live=live,
        state="waiting"
        if question or sign_in
        else job.state
        if live or job.ended
        else "interrupted",
        launch=launch,
        question=question,
        sign_in=sign_in,
        facts=job.facts if full or question else (),  # Nobody can approve what is not shown.
        stages=job.stages if question and not run else (),
        steps=steps.build(run) if run else (),
        message=message,
        run_id=job.run_id,
        plan=_plan_id(job) if isinstance(job.request, PlanOperation) else None,
        # Existing work can go to the tracker of another base, where this ID means another task.
        task=job.created_task.task_id
        if job.created_task and isinstance(job.request, TaskOperation)
        else None,
        applied=job.applied,
        unfinished=job.unfinished,
        phase=run.phase if run else "planning" if live and job.plan_id else None,
        branch=run.branch if run else None,
        pr=f"https://{run.pr.repository}/pull/{run.pr.number}" if run and run.pr else None,
        terminal=terminal.id if terminal else None,
        tool=_tool(job, run),
        can_finish=terminal is not None and terminal.can_finish,
        ready=ready,
        quiet=wrote if wrote and datetime.now(UTC) - wrote >= _QUIET else None,
    )


def recent(
    scope: Scope | str | None,
    opened: tuple[str, ...] = (),
    *,
    absence: tuple[datetime, datetime] | None = None,
) -> JobList:
    """Running actions, the latest results, and anything the requested view still needs."""
    running, ended = [], []
    try:
        registered = personal.registry().projects
    except personal.PersonalError:
        registered = ()
    known = {p.common_dir: p.alias for p in registered}
    marks = {p.alias: repo_groups.mark((p,)) for p in registered}
    for project, found in _histories(scope):
        rules = _rules(project)
        for saved in found:
            job, live = jobs.check(saved)  # Once, so that one view never mixes two moments.
            if not live:
                ended.append((job, rules))
            elif _withheld(job, rules):
                running.append(_hidden(job, live, _about(job, known)))
            else:
                running.append(_view(job, live, _about(job, known), full=job.id in opened))
    running.sort(key=lambda view: view.created, reverse=True)
    ended.sort(key=lambda item: item[0].created, reverse=True)
    results: list[JobView] = []
    room = _SHOWN
    for job, rules in ended:
        # Old records cost nothing here. Checking one against the exclusions can read a file.
        during_absence = absence is not None and absence[0] < job.updated <= absence[1]
        if job.id not in opened and not room and not during_absence:
            continue
        if not _withheld(job, rules):
            results.append(_view(job, False, _about(job, known), full=job.id in opened))
            room = max(0, room - 1)
        elif job.id in opened:
            results.append(_hidden(job, False, _about(job, known)))
    return JobList(
        jobs=tuple(
            job.model_copy(update={"marks": {name: marks[name] for name in job.projects or ()}})
            for job in (*running, *results)
        )
    )


def find(scope: Scope | str | None, job_id: str, *, stopping: bool = False) -> Job:
    """Accept the short ID that `wade jobs` prints when only one action matches."""
    matches = [
        (job, project)
        for project, found in _histories(scope)
        for job in found
        if job_id and job.id.startswith(job_id)
    ]
    if len(matches) != 1:
        raise jobs.JobError("No single action matches this ID. Check wade jobs.")
    job, project = matches[0]
    if not stopping and _withheld(job, _rules(project)):
        raise jobs.JobError("This repository excludes this work. You can only stop it.")
    return job


def _advances(job: Job, launches: bool) -> None:
    """A page that cannot start deliveries cannot move a running one forward either."""
    if not launches and not jobs.local(job.request):
        raise jobs.JobError("This page cannot continue deliveries. Open wade ui without --offline.")


def answer(repo: str | None, reply: JobAnswer, *, launches: bool = True) -> Outcome:
    job = find(repo, reply.job)
    _advances(job, launches)
    run = _run(job)
    asked = _decision(run)
    if run and asked and asked.id == reply.answer.question:
        if not reply.answer.fits(asked):
            raise jobs.JobError("Check your answer and try again.")
        saved = handoff.decide(run, reply.answer.approved)
        return Outcome(message=saved.message)
    receipt = jobs.answer(job.common, job.id, reply.answer)
    return Outcome(
        message={
            "accepted": "Answer saved.",
            "answered": "This was already answered elsewhere.",
            "stale": "This question is no longer open.",
        }[receipt]
    )


def command(scope: Scope | str | None, request: JobCommand, *, launches: bool = True) -> Outcome:
    job = find(scope, request.job, stopping=request.action == "stop")
    if request.action == "finish":
        _advances(job, launches)
    if request.action == "terminal":
        # Another tool can have opened since the page drew this one.
        current = job.terminal and job.terminal.id == request.terminal
        address = jobs.address(job) if current else None
        return Outcome(
            message="Terminal connected." if address else "This terminal is no longer available.",
            terminal_url=address,
        )
    jobs.request(job, request.action, request.terminal)
    return Outcome(
        message="Stopping. Your work is preserved."
        if request.action == "stop"
        else "Closing the session. WADE continues from here."
    )
