"""A synchronous controller owns a run across one or more interactive sessions."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from pathlib import Path

from wade.git import candidate
from wade.git.checkout import checkout_locations, origin_repository
from wade.git.sync import get_conflicted_files
from wade.models.recipe import Preview
from wade.models.run import Attempt, Authorization, Pull, Reply, Run
from wade.providers import delivery as github
from wade.services import approval, jobs, task_status
from wade.services.delivery import (
    adoption,
    coordination,
    handoff,
    preparation,
    questions,
    records,
    runtime,
    scope,
    terminal,
    writer,
)
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS

Advance = Callable[[Run], Reply]


def select(
    path: Path,
    *,
    task_id: str | None = None,
    pr: int | None = None,
    branch: str | None = None,
    exact_checkout: bool = False,
) -> Run | None:
    """Local lookup for the controller and cockpit."""
    run, _ = select_for_resume(
        path, task_id=task_id, pr=pr, branch=branch, exact_checkout=exact_checkout, offline=True
    )
    return run


def _active(matches: list[Run], prefer: Path | None = None) -> Run | None:
    active = [r for r in matches if r.phase != "published" or records.busy(r)]
    if prefer is not None:
        active = [r for r in active if r.checkout == prefer] or active
    if len(active) > 1:
        raise DeliveryError(
            "Several sessions match. Select --branch from " + ", ".join(r.branch for r in active)
        )
    return active[0] if active else None


def for_park(path: Path) -> Run | None:
    """Prefer the active owner. Check the last publication against Git when saving."""
    checkout, common = checkout_locations(path)
    local = [r for r in records.history(common) if r.checkout == checkout]
    return _active(local) or (local[0] if local else None)


def select_for_resume(
    path: Path,
    *,
    task_id: str | None,
    pr: int | None,
    branch: str | None,
    exact_checkout: bool,
    offline: bool,
) -> tuple[Run | None, Pull | None]:
    """Resolve a requested PR once, before preferring a parked run over a published one."""
    if task_id is not None and pr is not None:
        raise DeliveryError("Use a task ID or --pr, not both.")
    checkout, common = checkout_locations(path)
    repo = origin_repository(checkout)
    matches = [
        run
        for run in records.history(common)
        if (task_id is None or task_id in (run.preview.key.task_id, run.preview.custom_id))
        and (pr is None or (run.pr and run.pr.number == pr and run.pr.repository == repo))
        and (branch is None or run.branch == branch)
        and (not exact_checkout or checkout == run.checkout)
    ]
    current = None
    if (
        pr
        and not offline
        and (key := next((r.pr for r in matches if r.publication.confirmed), None))
    ):
        current = github.read(key)
        matches = [r for r in matches if records.claims_pr(r, current)]
        if not matches:
            raise DeliveryError(
                f"PR #{pr} is a different PR from the saved delivery. "
                "Inspect the saved work with --offline or adopt the current PR."
            )
    prefer = checkout if task_id is None and pr is None and branch is None else None
    if active := _active(matches, prefer):
        return active, current
    if matches and (pr is not None or task_id is not None):
        return matches[0], current
    return None, None


def _advance(run: Run, advance: Advance) -> Reply:
    """Save the complete reply for any caller who missed the original handoff."""
    if candidate.fingerprint(run) != run.fingerprint:
        raise DeliveryError("Work changed after submission. Inspect it before resuming.")
    result = advance(run)
    if result.kind == "progress" or (result.kind == "decision" and not result.question):
        raise DeliveryError("Incomplete controller result. Progress preserved.")
    # Only the operation that made and verified a change (commit, sync) may
    # move the recorded candidate. A late edit cannot inherit the assessment.
    if candidate.fingerprint(run) != run.fingerprint:
        result = Reply(
            kind="parked", message="Work changed during verification. Inspect it before resuming."
        )
    run.reply_fingerprint = run.fingerprint
    run.reply = result
    run.next_action = None
    if result.kind == "repair":
        run.phase = "writing"
    elif result.kind == "decision":
        run.phase = "decision"
    elif result.kind == "published":
        run.phase = "published"
    else:
        run.phase = "parked"
        run.next_action = result.message
    records.save(run)
    return result


def _step(run: Run, advance: Advance) -> None:
    try:
        requested = handoff.take_submission(run) or handoff.take_answer(run)
        if requested and run.phase == "closing":
            _advance(run, advance)
    except SETUP_ERRORS as exc:
        # A rejected request must leave a response for the still-open tool.
        run.retry_closing = run.phase == "closing" and run.head is not None
        run.phase = "parked"
        run.next_action = str(exc)
        run.reply = None
        records.save(run)


def _serve(run: Run, advance: Advance) -> None:
    """Run one interactive child while WADE handles completion requests."""
    run.phase = "writing"
    run.fingerprint = candidate.fingerprint(run)
    attempt = Attempt(
        stage="writer",
        participant=run.preview.recipe.writer,
        material=hashlib.sha256(writer.instructions(run).encode()).hexdigest(),
    )
    run.attempts.append(attempt)
    records.save(run)
    process: terminal.Writer | None = None
    finished = stopped = False
    try:
        with terminal.launch(run) as process:
            run.writer = process.pid
            records.save(run)
            while True:
                done = process.poll() is not None
                _step(run, advance)
                if done:
                    break
                if finished := jobs.finishing():
                    break
                time.sleep(0.2)
        if finished:
            _step(run, advance)  # The tool may have submitted while it was closing.
    except jobs.Stopped:
        stopped = True
        raise
    finally:
        # On interruption a PTY owner stops its child during context exit.
        # An inherited process may still be live and must retain its claim.
        code = process.poll() if process else 1
        if code is not None:
            if finished:
                code = 0  # The developer closed it. The tool did not fail.
            run.writer = None
            attempt.outcome = "cancelled" if stopped else "succeeded" if code == 0 else "failed"
            runtime.read_interactive(run, attempt)
            runtime.finish(run, attempt)
    if run.phase == "writing":
        run.phase = "parked"
        run.next_action = (
            "Writer failed. Check the tool and resume."
            if code
            else "Writer closed before delivery. Continue from the saved checkout."
        )
        run.fingerprint = candidate.fingerprint(run)
        records.save(run)


def _include_edits(run: Run) -> bool:
    if run.fingerprint is None:
        return True
    state = candidate.inspect(run)
    fingerprint = candidate.snapshot_fingerprint(state)
    if fingerprint == run.fingerprint:
        return True
    copying = run.adoption if run.phase == "preparing" else None
    conflicts = ", ".join(get_conflicted_files(run.checkout))
    if copying and conflicts:
        raise DeliveryError(f"Resolve and stage the conflicts in {run.checkout} before resuming.")
    paths = ", ".join(change.path for change in state.changes) or "committed edits"
    description = f"Work changed at {run.checkout} ({paths}). Include and recheck these edits?"
    if conflicts:
        # The merge also stages every clean change from the base. Name only what needs a hand.
        description = (
            f"Open the writer at {run.checkout} to resolve the merge conflicts in {conflicts}, "
            "then recheck everything?"
        )
    question = Authorization(action="include", evidence=fingerprint, description=description)
    if not approval.confirm_action(
        approval.bound(question.description, fingerprint), preparation.resume_command(run)
    ):
        return False
    if candidate.fingerprint(run) != fingerprint:
        raise DeliveryError("Work changed during confirmation. The edits are preserved.")
    run.approvals.append(question)
    run.fingerprint = fingerprint
    run.retry_closing = False
    # The repair is context for the next writer. Its original fingerprint
    # prevents a submission with new edits from reusing the old result.
    if not run.reply or run.reply.kind != "repair":
        run.reply = None
    if copying and copying.applied:
        # The working delta was already applied. Verify the developer's resolution
        # just like a conflict-free copy, without starting a writer.
        run.phase = "closing"
        run.next_action = None
    else:
        run.phase = "parked"
        run.next_action = (
            f"Resolve the merge conflicts in {conflicts}. Preserve the intent of both sides, "
            "stage the files and submit."
            if conflicts
            else "Inspect the developer's added edits and recheck them before delivery."
        )
        if run.submission and run.submission.park and run.submission.explanation:
            run.next_action += "\n" + run.submission.explanation
    records.save(run)
    return True


def _taken(run: Run, owner: Run) -> Reply:
    """The other delivery never saw a follow-up's instructions, so it cannot stand for them."""
    if run.instructions:
        raise DeliveryError(
            f"Another delivery on {owner.branch} started first. Your request was not sent. "
            "Repeat it when that one finishes."
        )
    return handoff.progress(owner)


def _drive(run: Run, advance: Advance, *, resume: bool) -> Reply:
    previous_writer = run.writer
    owner = records.claim(run, resume=resume)
    if owner is not run:
        return handoff.progress(owner) if resume else _taken(run, owner)
    try:
        planning_needed = run.preview.recipe.planning == "new" and not run.preview.plan
        if resume and run.prepared:
            if previous_writer:
                terminal.retire(run, previous_writer)
            candidate.inspect(run)
            # The previous writer was verified stopped before taking ownership.
            # An abrupt shutdown cannot supply a successful tool exit.
            for attempt in run.attempts:
                if attempt.stage in ("writer", "alternative") and attempt.outcome == "running":
                    attempt.outcome = "cancelled"
                    runtime.finish(run, attempt)
            if run.phase == "writing":
                handoff.take_submission(run)
            elif run.phase == "closing":
                handoff.clear_request(run)
            if run.scope_question:
                if waiting := questions.answer(run):
                    return waiting
                preparation.current_task(run, run.trusted or run.preview.target)
            # Planning requires a clean checkout and independently verifies its base.
            # A fast-forward during planning is never an edit to include in the PR.
            if not planning_needed and not _include_edits(run):
                return Reply(kind="parked", message=f"Work left unchanged at {run.checkout}.")
        preparation.prepare(run)
        if not resume:
            run.start_status = task_status.preapproved(run, "started")
        if planning_needed or (not resume and run.preview.plan and not run.preview.plan.reviewed):
            from wade.services.delivery import planning

            if planning_needed:
                if waiting := planning.for_delivery(run):
                    return waiting
            else:
                planning.review_reuse(run, run.preview.target)
        if run.adoption and not run.adoption.applied:
            adoption.copy(run)
        if run.retry_closing:
            run.phase = "closing"
            run.retry_closing = False
            records.save(run)
        if run.phase == "parked" and run.reply and run.reply.question:
            run.phase = "decision"
            records.save(run)
        was_decision = run.phase == "decision"
        while was_decision and not handoff.take_answer(run):
            if jobs.current():
                time.sleep(0.2)  # The page offers this decision beside the work.
            else:
                handoff.answer(run)
                handoff.take_answer(run)
                break
        if run.phase == "closing":
            result = _advance(run, advance)
            if result.kind != "repair":
                return result
        elif was_decision:
            return handoff.progress(run)
        if resume:
            try:
                if pending := scope.before_writer(run):
                    return pending
            except DeliveryError as exc:
                # A new project requirement leaves the same run resumable,
                # whether it was detected before the writer or during closing.
                run.phase = "parked"
                run.next_action = str(exc).partition("\n")[0]
                return Reply(kind="parked", message=str(exc))
            runtime.preflight(run.preview, run.root, compared=run.comparison is not None)
        from wade.services.delivery import alternatives, specialists

        if pending := specialists.before_writer(run):
            return pending
        if pending := alternatives.compare(run):
            return pending
        if run.phase == "closing":
            result = _advance(run, advance)
            if result.kind != "repair":
                return result
        _serve(run, advance)
        return handoff.progress(run)
    except SETUP_ERRORS as exc:
        run.next_action = str(exc)
        if run.phase == "closing":
            # Nothing is closing it any more. Resume retries from the same candidate.
            run.phase = "parked"
            run.retry_closing = True
            run.reply = None
        raise
    finally:
        run.controller = None
        records.save(run)


def start(path: Path, request: Preview, advance: Advance, *, continuation: str) -> Reply:
    return launch(preparation.propose(path, request), advance, continuation=continuation)


def launch(run: Run, advance: Advance, *, continuation: str) -> Reply:
    existing = records.conflict(run)
    if existing:
        return _taken(run, existing)
    if not run.prepared:
        candidate.ensure_available(run)
    job = jobs.current()
    if job:
        job.launch = "pending"
    try:
        approved = preparation.authorize(run, continuation)
    finally:
        if job:
            job.launch = None
    if not approved:
        if job:
            job.launch = "declined"
        return Reply(kind="parked", message="Launch declined. No worktree created.")
    reply = coordination.after_launch(run, _drive(run, advance, resume=False))
    if run.start_status:
        return reply.model_copy(
            update={"message": f"At start ·{run.start_status}\n{reply.message}"}
        )
    return reply


def resume(run: Run, advance: Advance) -> Reply:
    latest = records.load(run.common, run.id)
    if latest.phase == "published":
        return handoff.progress(latest)
    if records.controller_alive(latest):
        if latest.phase == "decision":
            return handoff.answer(latest)
        return handoff.progress(latest)
    if records.alive(latest.writer):
        raise DeliveryError(
            f"Writer may still be running at {latest.checkout}. Close it before resuming."
        )
    candidate.verify_source(latest)
    # Let the operator save a local answer even when the tracker is down.
    if not latest.scope_question:
        preparation.current_task(latest, latest.trusted or latest.preview.target)
    reply = coordination.after_launch(latest, _drive(latest, advance, resume=True))
    if latest.preview.warnings:
        return reply.model_copy(
            update={"message": "\n".join((*latest.preview.warnings, reply.message))}
        )
    return reply
