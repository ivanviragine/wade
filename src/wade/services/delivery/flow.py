"""Delivery from one approved preview, with a single closing path on every retry."""

from __future__ import annotations

import difflib
from collections.abc import Callable
from pathlib import Path

from wade.git import candidate, delivery_work
from wade.models.continuity import Checkpoint, WorkLinks
from wade.models.recipe import DeliveryTarget, Preview
from wade.models.run import Feedback, Reply, Run, StatusAction
from wade.providers import delivery as github
from wade.services import approval, continuity, delivery_preview, task_status
from wade.services.delivery import (
    assessment,
    controller,
    feedback,
    gates,
    handoff,
    plan_drafts,
    preparation,
    publication,
    records,
    verification,
)
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import resolve_target


def _scope(run: Run, target: DeliveryTarget) -> Reply | None:
    current = preparation.current_task(run, target)
    digest = delivery_preview.scope_digest(current)
    previous = run.preview.task
    if digest == run.preview.scope_digest:
        if current.keep_open and not previous.keep_open:
            run.preview = run.preview.model_copy(update={"task": current})
            records.save(run)
        return None
    if run.preview.plan:
        raise DeliveryError("The accepted plan needs review for the new scope before continuing.")
    changes = " ".join(
        difflib.unified_diff(
            [previous.title, *previous.body.splitlines()],
            [current.title, *current.body.splitlines()],
            lineterm="",
            n=1,
        )
    )
    if pending := gates.decide(
        run,
        "scope",
        gates.digest(run.preview.scope_digest, digest),
        f"Task requirements changed. {changes[:2500]} Accept scope and repeat verification?",
    ):
        return pending
    run.preview = run.preview.model_copy(update={"task": current, "scope_digest": digest})
    run.publication.covers_task = False
    run.publication.delivered = None
    run.publication.reviewed_base = None
    records.save(run)
    return None


def _refresh(run: Run) -> Reply | None:
    original = run.preview.target
    target = resolve_target(run.root, explicit=original.base)
    if target.default_branch != original.default_branch:
        raise DeliveryError("The default branch changed. Recheck the closure intent.")
    if pending := _scope(run, target):
        return pending
    old = (run.trusted or original).config
    new = target.config
    for stage in new.project.required_reviews:
        choice = getattr(run.preview.recipe, stage)
        if stage == "plan_review" and run.preview.plan and run.preview.plan.reviewed:
            continue
        if not choice or not choice.required:
            raise DeliveryError(
                f"The updated base requires {stage}. Revisit the recipe before delivery."
            )
    changed = (old.checks, old.knowledge, old.project.docs) != (
        new.checks,
        new.knowledge,
        new.project.docs,
    )
    if changed and (
        pending := gates.decide(
            run,
            "checks",
            target.config_digest,
            f"Verification changed on {target.base}. Use {new.checks.code} and {new.checks.docs} "
            f"with the updated rules at {target.revision[:10]}?",
        )
    ):
        return pending
    run.trusted = target
    return None


def _accept_commit(run: Run, head: str) -> None:
    run.head = head
    run.fingerprint = candidate.fingerprint(run)
    verification.ensure_current(run)
    records.save(run)


def close(run: Run) -> Reply:
    if not any(a.action == "launch" for a in run.approvals):
        raise DeliveryError("Cannot establish approval for this delivery.")

    def save_index(fingerprint: str) -> None:
        # A refused commit can leave the submission staged. A hook that also
        # changes the files or index still needs an explicit decision.
        run.fingerprint = fingerprint
        records.save(run)

    delivery_work.destination(run)
    for _ in range(3):
        if pending := _refresh(run):
            return pending
        target = run.trusted or run.preview.target
        head = delivery_work.commit(run, publication.title(run), on_staged=save_index)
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
                Reply(kind="published", message="Disputes recorded locally. No PR changes sent."),
            )
        if not run.head:
            raise DeliveryError("No verified candidate.")
        paths = delivery_work.paths(run.checkout, target.revision, run.head)
        if pending := verification.verify(run, paths):
            return pending
        result = assessment.assess(run, paths)
        if isinstance(result, Reply):
            return result
        scope = run.preview.scope_digest
        if pending := _scope(run, target):
            return pending
        if scope != run.preview.scope_digest:
            continue
        try:
            reply = publication.publish(run, result, paths)
            if reply.kind == "published" and run.feedback:
                reply = feedback.finish(run, reply)
            if reply.kind == "published" and run.status_actions:
                note = task_status.preapproved(run, "ready")
                return reply.model_copy(update={"message": reply.message + note})
            return reply
        except publication.BaseMovedError:
            continue
    return Reply(kind="parked", message="The target keeps moving. Resume once the branch settles.")


def _preflight(run: Run) -> None:
    recipe = run.preview.recipe
    if recipe.planning == "new" and not run.preview.plan:
        from wade.services.delivery import plan_runtime

        plan_runtime.preflight(recipe, run.root, generate=True)
    if recipe.implementation_review and recipe.implementation_review.runner != "wade":
        raise DeliveryError("This installation needs a WADE implementation reviewer.")
    if recipe.pr_review and recipe.pr_review.runner == "magoo":
        raise DeliveryError("This installation cannot start a Magoo PR review yet.")
    repository = delivery_work.destination(run)
    run.publication.repository_id = github.access(repository)


def start(
    path: Path,
    request: Preview,
    *,
    continuation: str,
    status_actions: tuple[StatusAction, ...] = (),
    request_review: bool = False,
) -> Reply:
    run = preparation.propose(path, request)
    run.status_actions = status_actions
    run.request_review = request_review
    existing = records.conflict(run)
    if existing:
        return handoff.progress(existing)
    _preflight(run)
    plan_drafts.attach(run, github.find(delivery_work.destination(run), run.branch))
    return controller.launch(run, close, continuation=continuation)


def continue_pr(
    saved: Run,
    instructions: str,
    continuation: str,
    *,
    show: Callable[[Preview], None],
    selection: Feedback | None = None,
    reviewed: str | None = None,
    request_review: bool = False,
    recipe: str | None = None,
) -> Reply:
    """Start a fresh run against the same verified PR without renewing its review allowance."""
    if saved.phase != "published" or not saved.pr or records.busy(saved):
        raise DeliveryError("Resume the existing writer first.")
    if not instructions.strip():
        raise DeliveryError("Describe the additional work for this PR.")
    pr = github.read(saved.pr)
    if (
        pr.state != "OPEN"
        or (selection and (pr.head != reviewed or pr.draft != selection.draft))
        or pr.branch != saved.branch
        or pr.base != saved.preview.target.base
        or delivery_work.clean(saved) != pr.head
        or candidate.branch_tip(saved.root, saved.branch) != pr.head
    ):
        raise DeliveryError("The open PR and its clean checkout must still match. Refresh first.")
    request = delivery_preview.preview(
        saved.root,
        saved.preview.key.task_id,
        base=pr.base,
        recipe=recipe or saved.preview.recipe.name,
        use_brief=saved.preview.plan is None,
        accepted=saved.preview.plan,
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
                update={"max_rounds": original.max_rounds, "optional": original.optional}
            )
            != original
        ):
            raise DeliveryError(
                "The PR review requirements changed. Check the approved reviewers first."
            )
        request = request.model_copy(
            update={"recipe": request.recipe.model_copy(update={"pr_review": original})}
        )
    run = preparation.propose(saved.root, request)
    run.checkout, run.branch, run.start = saved.checkout, pr.branch, pr.head
    run.prepared = True
    run.setup_completed = None
    run.pr = pr.key
    run.publication.expected = pr.head
    run.publication.confirmed = pr
    run.instructions = instructions
    run.request_review = request_review
    if selection:
        if saved.head == pr.head and saved.preview.scope_digest == request.scope_digest:
            run.publication.delivered = saved.publication.delivered
            run.publication.covers_task = saved.publication.covers_task
            run.publication.reviewed_base = saved.publication.reviewed_base
        run.feedback = selection
    show(request)
    _preflight(run)
    return controller.launch(run, close, continuation=continuation)


def park(path: Path, *, next_action: str | None) -> Checkpoint:
    run = controller.select(path, exact_checkout=True)
    if not run:
        return continuity.park(path, next_action=next_action)
    candidate.inspect(run)
    if records.busy(run) and run.phase in {"writing", "closing"}:
        response = handoff.submit(path, park=True, explanation=next_action or "")
        if response.kind != "parked":
            raise DeliveryError(response.message)
        run = records.load(run.common, run.id)
    last = run.checks[-1] if run.checks else None
    return continuity.park(
        path,
        next_action=next_action
        or run.next_action
        or (run.reply.message if run.reply else run.phase),
        links=WorkLinks(task=run.preview.key, pr=run.pr),
        last_check=f"{last.command} · {'passed' if last.passed else 'failed'}" if last else None,
    )


def resume(run: Run) -> Reply:
    if run.phase == "published" and run.pr:
        pr = github.read(run.pr)
        more = " Use --work with the change you want to make." if pr.state == "OPEN" else ""
        return Reply(kind="published", message=f"{pr.state} · {pr.url}.{more}")
    if run.phase == "decision" and run.reply and not approval.can_confirm():
        return run.reply
    if not approval.can_confirm() and not records.busy(run):
        return Reply(
            kind="parked",
            message=f"{run.checkout} · {run.next_action or run.phase}. "
            f"Continue in a terminal with {preparation.resume_command(run)}.",
        )
    return controller.resume(run, close)
