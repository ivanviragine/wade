"""Review scope changes before resuming a writer or publishing its work."""

from __future__ import annotations

import difflib
import shlex

from wade.models.recipe import DeliveryTarget
from wade.models.run import Reply, Run
from wade.services import approval, delivery_preview, requirements
from wade.services.delivery import gates, preparation, records
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import resolve_target


def reconcile(run: Run, target: DeliveryTarget) -> Reply | None:
    current = preparation.current_task(run, target)
    documents = requirements.read(run.root, target, current.body)
    digest = delivery_preview.scope_digest(current, documents)
    previous = run.preview.task
    plan = preparation.current_plan(run, target)
    updated = run.preview.model_copy(
        update={"task": current, "scope_digest": digest, "requirements": documents, "plan": plan}
    )
    before, after = requirements.agreement(run.preview), requirements.agreement(updated)
    if before == after:
        if current.keep_open and not previous.keep_open:
            run.preview = updated
            records.save(run)
        return None
    change = requirements.changes(run.preview.requirements, documents)
    if plan and (
        plan.scope_digest != digest
        or (run.preview.plan and run.preview.plan.reviewed and not plan.reviewed)
    ):
        command = shlex.join(["wade", "plan", "--issue", current.id, "--base", target.base])
        raise DeliveryError(
            f"The accepted plan needs review for the new scope. Run {command} and resume.\n{change}"
        )
    changes = "\n".join(
        difflib.unified_diff(
            [
                previous.title,
                *previous.body.splitlines(),
                *(run.preview.plan.content.splitlines() if run.preview.plan else []),
            ],
            [
                current.title,
                *current.body.splitlines(),
                *(plan.content.splitlines() if plan else []),
            ],
            lineterm="",
            n=1,
        )
    )
    if pending := gates.decide(
        run,
        "scope",
        gates.digest(before, after),
        f"Task requirements changed.\n{change}\n{changes[:2500]}"
        "\nAccept scope and repeat verification?",
    ):
        return pending
    run.preview = updated
    # A resubmission of the same work now answers a different question.
    run.last_failure = None
    # Keep a deliberate park note, not the previous scope's recovery instructions.
    run.next_action = run.submission.explanation if run.submission and run.submission.park else None
    if run.reply and run.reply.kind == "repair":
        run.reply = None
        run.reply_fingerprint = None
    run.publication.covers_task = False
    run.publication.delivered = None
    run.publication.reviewed_base = None
    records.save(run)
    return None


def refresh(run: Run) -> Reply | None:
    original = run.preview.target
    target = resolve_target(run.root, explicit=original.base)
    if target.default_branch != original.default_branch:
        raise DeliveryError("The default branch changed. Recheck the closure intent.")
    if pending := reconcile(run, target):
        return pending
    old = (run.trusted or original).config
    new = target.config
    preparation.check_required_reviews(run, target)
    changed = (old.checks, old.knowledge, old.project.docs, old.project.tests) != (
        new.checks,
        new.knowledge,
        new.project.docs,
        new.project.tests,
    )
    replacement = ""
    if run.preview.recipe.test_writer and not new.checks.code:
        raise DeliveryError(
            "Test first needs a code check on the base. Restore it before resuming."
        )
    if changed and run.test_first and run.test_first.command not in new.checks.code:
        replacement = (
            f" The original regression check ({run.test_first.command}) was removed. "
            f"Confirm that the new checks cover {', '.join(run.test_first.paths)}."
        )
    if changed and (
        pending := gates.decide(
            run,
            "checks",
            target.config_digest,
            f"Verification changed on {target.base}. Use {new.checks.code} and {new.checks.docs} "
            f"with the updated rules at {target.revision[:10]}?{replacement}",
        )
    ):
        return pending
    run.trusted = target
    return None


def before_writer(run: Run) -> Reply | None:
    """Show the changed inputs before paying for a new writer turn."""
    seen: set[str] = set()
    while pending := refresh(run):
        if not pending.question:
            return pending
        if pending.question.action in seen:
            raise DeliveryError("The inputs changed again during confirmation. Resume to review.")
        seen.add(pending.question.action)
        if not approval.confirm_action(
            pending.question.description, preparation.resume_command(run)
        ):
            note = (
                "Scope left unchanged."
                if pending.question.action == "scope"
                else "Writer not started."
            )
            return Reply(kind="parked", message=f"{note} Resume when ready.")
        run.approvals.append(pending.question)
        records.save(run)
    return None
