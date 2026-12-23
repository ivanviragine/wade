"""What the browser and `wade jobs` may see and ask of a running action."""

from __future__ import annotations

import hashlib
from pathlib import Path

from wade.models.cockpit import JobAnswer, JobCommand, JobList, JobView, Outcome
from wade.models.job import Job, Question
from wade.models.run import Run
from wade.services import daily, jobs, personal
from wade.services.delivery import handoff, plan_input, records, steps
from wade.services.delivery.records import DeliveryError

_SHOWN = 20  # Older results stay in the delivery history.


def _projects(repo: str | None) -> list[Path]:
    """Only registered repositories, whatever ID the browser sends."""
    if repo:
        return [daily.selection(repo).common_dir]
    return [project.common_dir for project in personal.registry().projects]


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


def _planned(job: Job) -> bool:
    if not job.plan_id:
        return False
    try:
        plan = records.plan(job.common, job.plan_id)
        return plan is not None and plan_input.pending(plan) is not None
    except DeliveryError:
        return False


def _view(job: Job) -> JobView:
    live = jobs.live(job)
    run = _run(job) if live else None
    question = (job.question or _decision(run)) if live else None
    terminal = job.terminal if live else None
    message = job.message
    planned = terminal is not None and _planned(job)
    if planned:
        message = "Plan received. Finish the session so WADE can review it."
    elif run and not question:
        message = run.next_action or (run.reply.message if run.reply else "")
    elif not live and not job.ended:
        message = "This action stopped unexpectedly. Work preserved. Resume it from the task."
    return JobView(
        id=job.id,
        project=job.project,
        label=job.label,
        subject=job.subject,
        work=job.work,
        created=job.created,
        updated=job.updated,
        live=live,
        state="waiting" if question else job.state if live or job.ended else "interrupted",
        question=question,
        facts=job.facts,
        steps=steps.build(run) if run else (),
        message=message,
        run_id=job.run_id,
        phase=run.phase if run else "planning" if live and job.plan_id else None,
        branch=run.branch if run else None,
        pr=f"https://{run.pr.repository}/pull/{run.pr.number}" if run and run.pr else None,
        terminal=terminal.id if terminal else None,
        can_finish=terminal is not None and terminal.can_finish,
        ready=planned
        or bool(terminal and run and run.phase == "published" and records.alive(run.writer)),
    )


def recent(repo: str | None) -> JobList:
    views = [_view(job) for job in jobs.history(_projects(repo))]
    running = [view for view in views if view.live]
    ended = [view for view in views if not view.live]
    return JobList(jobs=(*running, *ended[: max(0, _SHOWN - len(running))]))


def find(repo: str | None, job_id: str) -> Job:
    """Accept the short ID that `wade jobs` prints when only one action matches."""
    matches = [job for job in jobs.history(_projects(repo)) if job.id.startswith(job_id)]
    if len(matches) != 1:
        raise jobs.JobError("No single action matches this ID. Check wade jobs.")
    return matches[0]


def answer(repo: str | None, reply: JobAnswer) -> Outcome:
    job = find(repo, reply.job)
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


def command(repo: str | None, request: JobCommand) -> Outcome:
    job = find(repo, request.job)
    if request.action == "terminal":
        address = jobs.address(job)
        return Outcome(
            message="Terminal connected." if address else "This terminal is no longer available.",
            terminal_url=address,
        )
    jobs.request(job, request.action)
    return Outcome(
        message="Stopping. Your work is preserved."
        if request.action == "stop"
        else "Closing the session. WADE continues from here."
    )
