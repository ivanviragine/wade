"""The writer requests completion. Only the controller may advance the delivery."""

from __future__ import annotations

import time
from contextlib import AbstractContextManager
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from wade.git import candidate
from wade.git.checkout import checkout_locations
from wade.models.run import Decision, FeedbackResponse, Reply, Run, Submission
from wade.services import approval
from wade.services.delivery import coordination, feedback, questions, records
from wade.services.delivery.preparation import resume_command
from wade.services.delivery.records import DeliveryError
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_REQUEST = ("handoff",)
_ANSWER = ("delivery", "answers")
_RUNS = ("delivery", "runs")
# Room for evidence on every finding that one run accepts.
_LIMIT = 4 * 1024 * 1024


def progress(run: Run) -> Reply:
    if run.phase == "decision" and run.reply:
        return run.reply
    if run.phase == "published" and run.reply:
        choice = coordination.review_on_exit(run)
        if choice and records.alive(run.writer) and records.controller_alive(run):
            target = "the Magoo PR review" if choice.runner == "magoo" else "the GitHub request"
            note = f"\nClose the writer so WADE can continue with {target}."
            return run.reply.model_copy(update={"message": run.reply.message + note})
        return run.reply
    if not records.controller_alive(run) or run.phase == "parked":
        detail = run.next_action or "Work preserved."
        return Reply(kind="parked", message=f"{detail} Continue with {resume_command(run)}.")
    if run.phase == "writing" and run.reply and run.reply.kind == "repair":
        return run.reply
    return Reply(kind="progress", message=f"{run.branch} · {run.phase} in {run.checkout}")


def _lock_key(run: Run) -> Path:
    return run.common / ".wade" / "delivery" / run.id


def _pending(root: Path, directory: tuple[str, ...], ticket: str) -> bytes | None:
    try:
        return safe_state.read_state_file_strict(
            root, directory, ticket + ".json", max_bytes=_LIMIT
        )
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
        raise DeliveryError("Could not read the pending handoff. Inspect the saved work.") from exc


def submit(
    path: Path,
    *,
    explanation: str = "",
    wait: float = 10,
    park: bool = False,
    question: str | None = None,
    responses: tuple[FeedbackResponse, ...] = (),
) -> Reply:
    """Bound the caller's wait without cancelling the request or creating a new one."""
    root, common = checkout_locations(path)
    run = next((r for r in records.history(common) if r.checkout == root), None)
    if not run:
        raise DeliveryError("Run wade submit from the active task worktree.")
    with file_lock(_lock_key(run), create_parent=False):
        run = records.load(common, run.id)
        if park and (run.phase != "writing" or _pending(root, _REQUEST, run.ticket)):
            raise DeliveryError("WADE is busy. Wait for the current result before parking.")
        if run.phase not in ("writing", "closing") or not records.controller_alive(run):
            return progress(run)
        if run.phase == "writing" and _pending(root, _REQUEST, run.ticket) is None:
            fingerprint = candidate.fingerprint(run)
            previous = run.submission
            feedback.validate(run, responses)
            if previous and fingerprint in (run.reply_fingerprint, previous.fingerprint):
                answered = {row.item: row for row in (*previous.responses, *responses)}
                responses = tuple(answered[i] for i in sorted(answered))
            if (
                not park
                and previous
                and run.reply
                and run.reply.kind == "repair"
                and fingerprint == run.reply_fingerprint
                and responses == previous.responses
                and (not explanation or explanation == previous.explanation)
            ):
                return run.reply
            request = Submission(
                ticket=run.ticket,
                fingerprint=fingerprint,
                explanation=explanation,
                park=park,
                question=question,
                responses=responses,
            )
            if not safe_state.atomic_write_state_file(
                root,
                _REQUEST,
                run.ticket + ".json",
                request.model_dump_json().encode(),
                max_bytes=_LIMIT,
            ):
                raise DeliveryError("Could not save the completion request in this checkout.")
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        current = records.load(common, run.id)
        if current.phase != "closing" and (
            run.phase == "closing" or current.ticket != run.ticket or current.phase != "writing"
        ):
            return progress(current)
        if not records.controller_alive(current):
            return progress(current)
        time.sleep(0.2)
    return Reply(
        kind="progress",
        message="WADE is checking this submission. Repeat wade submit for the result.",
    )


def take_submission(run: Run) -> bool:
    """Claim once before dispatch. An interrupted claim remains recoverable."""
    if run.phase != "writing":
        return False
    with file_lock(_lock_key(run), create_parent=False):
        raw = _pending(run.checkout, _REQUEST, run.ticket)
        if raw is None:
            return False
        try:
            request = Submission.model_validate_json(raw)
        except ValidationError:
            raise DeliveryError("Invalid writer request. Inspect the checkout.") from None
        if request.ticket != run.ticket:
            raise DeliveryError("Completion request belongs to another submission.")
        feedback.validate(run, request.responses)
        if run.feedback:
            answered = {row.item for row in request.responses}
            run.feedback.unanswered = {
                item.id: item.revision
                for n, item in enumerate(run.feedback.items, 1)
                if n not in answered
            }
        run.submission = request
        run.fingerprint = request.fingerprint
        if request.park:
            run.phase = "parked"
            run.next_action = request.explanation or (
                run.reply.message if run.reply else "Continue writing."
            )
            if run.feedback and (waiting := feedback.pending(run.feedback)):
                run.next_action += "\n" + waiting
            if request.question:
                questions.remember(run, request.question, request.fingerprint)
        else:
            run.phase = "closing"
            run.reply = None
        run.ticket = uuid4().hex
        records.save(run)
        clear_request(run)
        return True


def clear_request(run: Run) -> None:
    if not run.submission:
        return
    ticket = run.submission.ticket
    if _pending(run.checkout, _REQUEST, ticket) is not None and not safe_state.delete_state_file(
        run.checkout, _REQUEST, ticket + ".json"
    ):
        raise DeliveryError("Could not remove the writer request. Work preserved.")


def answer(run: Run) -> Reply:
    """Accept the answer to the decision attached to this exact revision."""
    if run.phase != "decision" or not run.reply or not run.reply.question:
        return progress(run)
    question = run.reply.question
    if candidate.fingerprint(run) != run.fingerprint:
        raise DeliveryError("Work changed while waiting. Park and recheck it before deciding.")
    return decide(run, approval.confirm_action(question.description, resume_command(run)))


def _deciding(run: Run) -> AbstractContextManager[None]:
    """Hold a lock beside the run. Terminals can disagree about the temp folder."""
    return safe_state.hold_state_file(run.common, _RUNS, run.id + ".lock")


def decide(run: Run, approved: bool) -> Reply:
    """Relay the developer's decision to the controller. The first answer stands."""
    if not run.reply or not run.reply.question:
        return progress(run)
    question = run.reply.question
    with _deciding(run):
        latest = records.load(run.common, run.id)
        if latest.reply != run.reply or latest.ticket != run.ticket or latest.phase != "decision":
            return progress(latest)
        if candidate.fingerprint(latest) != latest.fingerprint:
            raise DeliveryError(
                "Work changed while this was waiting. Stop the running action, "
                "then resume it to recheck the edits."
            )
        response = Decision(question=question, approved=approved)
        if raw := _pending(run.common, _ANSWER, run.ticket):
            earlier = Decision.model_validate_json(raw)
            if earlier != response:
                answer = "approved" if earlier.approved else "declined"
                return Reply(kind="progress", message=f"This was already {answer} elsewhere.")
        elif not safe_state.atomic_write_state_file(
            run.common, _ANSWER, run.ticket + ".json", response.model_dump_json().encode()
        ):
            raise DeliveryError("Could not relay your decision. Try resume again.")
    return Reply(kind="progress", message=f"Decision saved for the existing run in {run.checkout}.")


def take_answer(run: Run) -> bool:
    if run.phase != "decision" or not run.reply or not run.reply.question:
        return False
    with _deciding(run):
        ticket = run.ticket
        raw = _pending(run.common, _ANSWER, ticket)
        if raw is None:
            return False
        response = Decision.model_validate_json(raw)
        if response.question != run.reply.question or candidate.fingerprint(run) != run.fingerprint:
            raise DeliveryError(
                "The decision no longer matches the work. Recheck before continuing."
            )
        if response.approved:
            run.approvals.append(response.question)
            run.phase = "closing"
            run.reply = None
        elif response.question.action == "incomplete":
            # Declining incomplete coverage asks for a retry of this review.
            run.phase = "closing"
            run.reply = None
            last = next(a for a in reversed(run.attempts) if a.incomplete)
            last.retry_requested = True
        else:
            run.phase = "parked"
            run.retry_closing = response.question.action == "push"
            run.next_action = "Decision declined. Work preserved."
        run.ticket = uuid4().hex
        records.save(run)
        safe_state.delete_state_file(run.common, _ANSWER, ticket + ".json")
        return True
