"""Delivery from one approved preview, with a single closing path on every retry."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from wade.git import candidate, delivery_work
from wade.models.continuity import Checkpoint
from wade.models.recipe import Preview
from wade.models.run import Feedback, Pull, Reply, Run, StatusAction
from wade.providers import delivery as github
from wade.providers import published
from wade.services import (
    approval,
    continuity,
    delivery_preview,
    knowledge_proposals,
    requirements,
    task_status,
)
from wade.services.delivery import (
    adoption,
    assessment,
    controller,
    coordination,
    feedback,
    gates,
    handoff,
    magoo,
    plan_drafts,
    preparation,
    publication,
    questions,
    records,
    scope,
    specialists,
    verification,
)
from wade.services.delivery.records import DeliveryError


def _accept_commit(run: Run, head: str) -> None:
    run.head = head
    run.fingerprint = candidate.fingerprint(run)
    verification.ensure_current(run)
    records.save(run)


def close(run: Run) -> Reply:
    if not any(a.action == "launch" for a in run.approvals):
        raise DeliveryError("Cannot establish approval for this delivery.")

    def check_candidate(tree: str, fingerprint: str | None) -> None:
        # A refused commit can leave the submission staged. A hook that also
        # changes the files or index still needs an explicit decision.
        if fingerprint is not None:
            run.fingerprint = fingerprint
            records.save(run)
        knowledge_proposals.check_new_receipts(run, tree)

    delivery_work.destination(run)
    movements = 0
    while movements < 3:
        if pending := scope.refresh(run):
            return pending
        target = run.trusted or run.preview.target
        try:
            head = delivery_work.commit(run, publication.title(run), on_candidate=check_candidate)
        except DeliveryError:
            raise
        except ValueError as exc:
            return gates.repair(run, [str(exc)])
        _accept_commit(run, head)
        if not run.feedback or head != run.start:
            head = delivery_work.sync(run, target.revision)
            _accept_commit(run, head)
        if (
            run.feedback
            and run.submission
            and run.pr
            and (
                head == run.start
                or not delivery_work.paths(
                    run.checkout, delivery_work.correction_base(run, target.revision), head
                )
            )
        ):
            if any(r.outcome == "fixed" for r in run.submission.responses):
                return gates.repair(
                    run, ["A claimed fix needs a change relative to the reviewed PR."]
                )
            if head != run.start:
                return Reply(
                    kind="parked",
                    message=(
                        "Local commits leave no net change. Inspect them before resuming. "
                        "Keep the commits and add a fix, or restore the checkout to "
                        f"{run.start} to submit disputes only."
                    ),
                )
            # A dispute is local evidence against the original comments.
            # It neither updates the PR nor certifies a newer head or base.
            return feedback.finish(
                run,
                Reply(
                    kind="published",
                    message="Disputes recorded locally. No PR changes sent."
                    if run.submission.responses
                    else "No PR changes sent.",
                ),
            )
        if not run.head:
            raise DeliveryError("No verified candidate.")
        paths = delivery_work.paths(run.checkout, target.revision, run.head)
        if pending := verification.verify(run, paths):
            return pending
        result = assessment.assess(run, paths)
        if isinstance(result, Reply):
            return result
        if specialists.documentation(run, result):
            # Verify the helper's changes like every other edit.
            continue
        reviewed = requirements.agreement(run.preview)
        if pending := scope.reconcile(run, target):
            return pending
        if reviewed != requirements.agreement(run.preview):
            movements += 1
            continue
        try:
            reply = publication.publish(run, result, paths)
            if branch := magoo.previous(run.attempts):
                note = f"\nLocal branch review · magoo report {branch.run_id} in {run.root}"
                reply = reply.model_copy(update={"message": reply.message + note})
            if reply.kind == "published" and run.feedback:
                reply = feedback.finish(run, reply)
            if reply.kind == "published" and run.status_actions:
                confirmed = run.publication.confirmed
                note = task_status.preapproved(
                    run, "draft" if confirmed and confirmed.draft else "ready"
                )
                return reply.model_copy(update={"message": reply.message + note})
            return reply
        except publication.BaseMovedError:
            movements += 1
            continue
    return Reply(kind="parked", message="The target keeps moving. Resume once the branch settles.")


def _preflight(run: Run) -> None:
    recipe = run.preview.recipe
    if recipe.planning == "new" and not run.preview.plan:
        from wade.services.delivery import plan_runtime

        plan_runtime.preflight(recipe, run.root, generate=True)
    repository = delivery_work.destination(run)
    run.publication.repository_id = github.identity(repository)


def start(
    path: Path,
    request: Preview,
    *,
    continuation: str,
    status_actions: tuple[StatusAction, ...] | None = None,
    adopted: adoption.Offer | None = None,
    request_review: bool = False,
) -> Reply:
    if adopted:
        request = adoption.existing_work(request)
    run = preparation.propose(path, request)
    run.status_actions = (
        task_status.automatic(request.target) if status_actions is None else status_actions
    )
    if adopted:
        if request.recipe.test_writer:
            raise DeliveryError(
                "Adoption starts with existing changes. Choose a recipe without test_writer."
            )
        adoption.attach(run, adopted)
    run.request_review = request_review
    existing = records.conflict(run)
    if existing:
        return handoff.progress(existing)
    _preflight(run)
    if not run.pr:
        plan_drafts.attach(run, github.find(delivery_work.destination(run), run.destination_branch))
    return controller.launch(run, close, continuation=continuation)


def _current_pr(run: Run, current: Pull | None) -> Pull:
    """Verify identity before displaying a saved delivery or continuing its work."""
    assert run.pr
    pr = current or github.read(run.pr)
    if not run.matches_pr(pr):
        raise DeliveryError("The PR changed identity. Check the delivery before continuing.")
    return pr


_UPDATE = "Keep the delivered behavior. Only fix what the updated base or its checks break."


def continue_pr(
    saved: Run,
    instructions: str | None,
    continuation: str,
    *,
    show: Callable[[Preview], None],
    current: Pull | None = None,
    selection: Feedback | None = None,
    reviewed: str | None = None,
    request_review: bool = False,
    recipe: str | None = None,
    repairs: str | None = None,
) -> Reply:
    """Start a fresh run against the same verified PR without renewing its review allowance.

    Without instructions, sync the base and recheck. A writer opens only for repairs.
    `repairs` names the commit whose failed checks the instructions describe.
    """
    if saved.phase != "published" or not saved.pr or records.busy(saved):
        raise DeliveryError("Resume the existing writer first.")
    update = instructions is None
    if instructions is not None and not instructions.strip():
        raise DeliveryError("Describe the additional work for this PR.")
    pr = _current_pr(saved, current)
    if update and pr.state == "OPEN" and pr.draft:
        raise DeliveryError("Mark the PR ready before updating it. This one is a draft.")
    if (
        pr.state != "OPEN"
        or (selection and (pr.head != reviewed or pr.draft != selection.draft))
        or (repairs and pr.head != repairs)
        or pr.branch != saved.destination_branch
        or pr.base != saved.preview.target.base
        or delivery_work.clean(saved) != pr.head
        or candidate.branch_tip(saved.root, saved.destination_branch) != pr.head
    ):
        raise DeliveryError("The open PR and its clean checkout must still match. Refresh first.")
    request = delivery_preview.preview(
        saved.root,
        saved.preview.key.task_id,
        base=pr.base,
        external=pr.external,
        recipe=recipe or saved.preview.recipe.name,
        use_brief=saved.preview.plan is None,
        accepted=preparation.current_plan(saved, saved.trusted or saved.preview.target),
    )
    fixing = selection or update or repairs
    if fixing and (request.recipe.test_writer or request.recipe.alternatives):
        # Disputed comments, failed checks and an updated base need no new code to test or compare.
        request = request.model_copy(
            update={
                "recipe": request.recipe.model_copy(
                    update={"test_writer": None, "alternatives": None}
                )
            }
        )
    if request.key != saved.preview.key:
        raise DeliveryError("The PR's tracker changed. Review the task link.")
    # The PR has already been implemented. Preserve its current body on follow-ups.
    request = request.model_copy(update={"scaffold": None})
    # Corrections and additional work may change the internal review depth.
    # A different allowance or default offer cannot rewrite a published PR.
    original, selected = saved.preview.recipe.pr_review, request.recipe.pr_review
    if original != selected:
        if (
            not original
            or not selected
            or selected.model_copy(
                update={
                    "max_rounds": original.max_rounds,
                    "optional": original.optional,
                    "reviewers": original.reviewers
                    if request.unavailable_reviewers
                    else selected.reviewers,
                }
            )
            != original
        ):
            raise DeliveryError(
                "The PR review requirements changed. Check the approved reviewers first."
            )
        unavailable = []
        for reviewer in original.reviewers if (request_review or original.required) else ():
            try:
                published.check_reviewers(pr.key.repository, (reviewer,))
            except ValueError:
                unavailable.append(reviewer)
        request = request.model_copy(
            update={
                "recipe": request.recipe.model_copy(update={"pr_review": original}),
                "unavailable_reviewers": tuple(unavailable),
            }
        )
    run = preparation.propose(saved.root, request)
    run.status_actions = task_status.follow_up(saved, request)
    run.checkout, run.branch, run.start = saved.checkout, saved.branch, pr.head
    run.checkout_id = saved.checkout_id
    run.pr_branch = saved.pr_branch
    run.prepared = True
    run.setup_completed = None
    run.pr = pr.key
    run.publication.expected = pr.head
    run.publication.confirmed = pr
    run.instructions = instructions if instructions is not None else _UPDATE
    run.request_review = request_review
    if update:
        # Like an adopted change, this starts with work that is ready to verify.
        run.update_only = True
        run.phase = "closing"
        run.fingerprint = candidate.fingerprint(run)
    if selection:
        if saved.head == pr.head and requirements.agreement(
            saved.preview
        ) == requirements.agreement(request):
            run.publication.delivered = saved.publication.delivered
            run.publication.covers_task = saved.publication.covers_task
            run.publication.reviewed_base = saved.publication.reviewed_base
        run.feedback = selection
    show(request)
    _preflight(run)
    return controller.launch(run, close, continuation=continuation)


def park(path: Path, *, next_action: str | None, question: str | None = None) -> Checkpoint:
    run = controller.for_park(path)
    if not run or run.phase == "published":
        if question is not None:
            raise DeliveryError(
                "Use --question in a managed writer checkout or --next for a local note."
            )
        return continuity.park(path, next_action=next_action, delivery=run)
    candidate.inspect(run)
    if records.busy(run) and run.phase in {"writing", "closing"}:
        response = handoff.submit(path, park=True, explanation=next_action or "", question=question)
        if response.kind != "parked":
            raise DeliveryError(response.message)
        run = records.load(run.common, run.id)
        # A stopped controller also reports "parked". Only the saved run
        # can confirm that the writer's question reached the controller.
        if question is not None and (
            not run.scope_question or run.scope_question.text != question.strip()
        ):
            raise DeliveryError(
                "WADE could not confirm the question was saved. "
                "Close the writer and resume before asking again."
            )
    elif question is not None:
        questions.replace(run, question)
    last = run.checks[-1] if run.checks else None
    return continuity.park(
        path,
        next_action=next_action or (run.next_action if question else None),
        delivery=run,
        last_check=f"{last.command} · {'passed' if last.passed else 'failed'}" if last else None,
    )


def resume(run: Run, *, ask: str | None = None, current: Pull | None = None) -> Reply:
    if ask is not None:
        return questions.post(run, ask)
    if run.phase == "published" and run.pr:
        pr = _current_pr(run, current)
        more = " Use --work with the change you want to make." if pr.state == "OPEN" else ""
        message = f"{pr.state} · {pr.url}.{more}" + coordination.review_status_hint(run)
        return Reply(kind="published", message=message)
    if run.phase == "decision" and run.reply and not approval.can_confirm():
        return gates.decision(run, run.reply.question) if run.reply.question else run.reply
    if not approval.can_confirm() and not records.busy(run):
        return Reply(
            kind="parked",
            message=f"{run.checkout} · {(run.next_action or run.phase).rstrip('.')}. "
            f"Continue with {preparation.resume_command(run)}.",
        )
    return controller.resume(run, close)
