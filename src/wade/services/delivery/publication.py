"""Publish a verified candidate once, preserving human text and recording remote outcomes."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime

from wade.git import candidate, delivery_work
from wade.models.recipe import Preview
from wade.models.run import Pull, Reply, Run, Verdict
from wade.models.task import TaskReference
from wade.providers import delivery as github
from wade.services.delivery import coordination, gates, preparation, records, verification
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import resolve_target
from wade.utils.markdown import replace_owned_section, scan_markdown_structure

_CLOSE = re.compile(
    r"\b(?:fix(?:es|ed)?|clos(?:e[sd]?|ing)|resolv(?:e[sd]?|ing))\s*:?\s+"
    r"(?:(?:[\w.-]+/[\w.-]+)?#\d+|https?://[^\s]+/issues/\d+)",
    re.I,
)

# Someone chose this after the approval. Rechecking must not undo it.
_NOW_DRAFT = "The PR is now a draft. Mark it ready before resuming the update."


class BaseMovedError(DeliveryError):
    """Return to sync and invalidate stale results."""


def reference(request: Preview, *, partial: bool = False) -> str:
    ref = TaskReference(provider=request.key.provider, task_id=request.key.task_id)
    if not ref.is_github_issue:
        return "Refs " + ref.label
    if (
        partial
        or request.task.keep_open
        or request.target.base != request.target.default_branch
        or "merged" in request.target.config.provider.status_rules
    ):
        return f"Refs {ref.label}"
    return ref.reference_line(True)


def plain(value: str) -> str:
    text = " ".join(value.split()).replace("<!--", "&lt;!--").replace("@", "&#64;")
    return _CLOSE.sub(lambda m: m.group().replace("#", "issue ").replace("://", "[:]//"), text)


def title(run: Run) -> str:
    value = plain(run.preview.task.title)
    if not re.match(r"^[a-z]+(?:\([^)]+\))?!?: ", value):
        value = "fix: " + value
    return value[:240]


def summary(run: Run, result: Verdict, paths: tuple[str, ...], body: str) -> str:
    """Refresh managed delivery text without losing human notes or an existing plan."""
    if run.preview.scaffold:
        updated = replace_owned_section(
            body,
            name="plan",
            heading=None,
            content=run.preview.plan.content.strip().replace("@", "&#64;")
            if run.preview.plan
            else "",
        )
        if _body(updated) != _body(body) and draft_digest(body) != run.preview.scaffold.body_digest:
            raise DeliveryError(
                "The draft plan changed. Check the current proposal before publishing."
            )
        body = updated
    line = reference(run.preview, partial=result.partial)
    lines = [line, "", "## Summary", "", plain(result.review.summary)]
    if run.preview.scaffold and not run.preview.plan:
        lines.append("\nDelivered against the current issue brief.")
    if result.partial:
        lines.append("\nPartial delivery. The task remains open.")
    if result.draft:
        lines.extend(("\n### Disputed findings", ""))
        lines.extend("- " + plain(f.description) for f in result.review.findings if f.blocking)
        review = run.preview.recipe.implementation_review
        if review and review.runner == "magoo":
            lines.append("The writer disputes the local review. Human review is needed.")
        elif run.submission:
            lines.extend(("", "Writer response — " + plain(run.submission.explanation)))
    lines.extend(("", "### Changed paths", ""))
    lines.extend(f"- {plain(p)}" for p in paths[:30])
    if len(paths) > 30:
        lines.append(f"- {len(paths) - 30} more paths in the diff")
    lines.extend(("", "### Verification", ""))
    cmds = verification.commands(run)
    lines.extend(f"- Passed `{plain(name)}`" for name in cmds)
    if not cmds:
        lines.append("- No project check commands configured.")
    lines.append("- Documentation — " + plain(result.review.docs_reason))
    if run.preview.recipe.implementation_review:
        state = (
            "disputed" if result.draft else "incomplete" if result.incomplete_review else "passed"
        )
        lines.append("- Implementation review — " + state)
    else:
        lines.append("- Implementation review deferred to the published PR.")
    risks = (
        *result.review.risks,
        *(f.description for f in result.review.findings if not f.blocking),
    )
    if risks:
        lines.extend(("", "### Remaining concerns", ""))
        lines.extend("- " + plain(risk) for risk in risks)
    return replace_owned_section(
        body, name="summary", heading=None, content="\n".join(lines), migrate_legacy=False
    )


def check_commit_text(content: str) -> None:
    if _CLOSE.search(content):
        raise DeliveryError(
            "Commit messages contain issue closing keywords. Check them before pushing."
        )


def check_draft_text(content: str) -> None:
    if _CLOSE.search(content):
        raise DeliveryError("Remove issue closing keywords from the plan before sharing a draft.")


def draft_digest(body: str) -> str:
    """A teammate may add notes outside both managed sections."""
    check_draft_text(body)
    body = body.replace("\r\n", "\n")
    fields = scan_markdown_structure(body)
    plan = fields.owned("plan")
    summary = fields.owned("summary")
    if not plan or not summary:
        raise DeliveryError("The planning draft lost its plan or summary. Inspect the PR first.")
    return gates.digest(
        body[plan.start : plan.end].rstrip("\n"), body[summary.start : summary.end].rstrip("\n")
    )


def draft_body(reference_line: str, content: str) -> str:
    """Keep the accepted plan outside the summary that delivery will replace."""
    check_draft_text(content)
    summary = replace_owned_section(
        "",
        name="summary",
        heading=None,
        content=reference_line + "\n\nPlanned work. Implementation pending.",
    )
    return replace_owned_section(
        summary, name="plan", heading=None, content=content.strip().replace("@", "&#64;")
    )


def _readiness(run: Run, pull: Pull, result: Verdict) -> Reply | None:
    """The approval covered a ready PR. A draft since then needs its own decision."""
    if not pull.draft:
        if not run.feedback:  # An earlier answer was about an earlier draft.
            run.approvals = [item for item in run.approvals if item.action != "readiness"]
        return None
    if run.update_only:
        raise DeliveryError(_NOW_DRAFT)
    agreed = run.publication.confirmed
    if result.draft or run.feedback or not agreed or agreed.draft:
        return None
    return gates.decide(
        run,
        "readiness",
        gates.digest(run.id, pull.node_id),
        f"PR #{pull.key.number} is now a draft. Mark it ready once this work is pushed?",
    )


def _match(run: Run, pull: Pull, head: str, result: Verdict) -> None:
    if (
        pull.key.repository != run.repository
        or (run.pr and pull.key != run.pr)
        or (run.publication.confirmed and not run.matches_pr(pull))
        or pull.state != "OPEN"
        or pull.branch != run.destination_branch
        or pull.base != run.preview.target.base
        or pull.head != head
        or (run.feedback and pull.draft != run.feedback.draft)
    ):
        raise DeliveryError(
            "The PR destination, state or head changed. Review it before continuing."
        )
    if result.draft and not pull.draft:
        raise DeliveryError("This PR is ready. Changing it to a draft needs a separate decision.")
    _closure(run, result, pull.body, pull.closing)


def _closure(run: Run, result: Verdict, body: str, links: tuple[str, ...]) -> None:
    verify_closure(run, reference(run.preview, partial=result.partial), body, links)


def verify_closure(run: Run | None, intended: str, body: str, links: tuple[str, ...]) -> None:
    allowed = set()
    if run and intended.startswith("Closes ") and run.repository:
        allowed.add(run.repository.split("/", 1)[1] + "#" + run.preview.key.task_id)
    if set(links) - allowed or any(match.group() != intended for match in _CLOSE.finditer(body)):
        raise DeliveryError(
            "A PR link or closing keyword would close an unapproved task. "
            "Remove the closing link or change the keyword to Refs on the PR, then resume."
        )


def _target(run: Run) -> None:
    verification.ensure_current(run)
    target = run.trusted or run.preview.target
    current = resolve_target(run.root, explicit=target.base, external=run.preview.target.external)
    if (current.default_branch, current.base) != (target.default_branch, target.base):
        raise DeliveryError("The destination or default branch changed. Check task closure intent.")
    if current.revision != target.revision or current.config_digest != target.config_digest:
        raise BaseMovedError("The target advanced.")
    preparation.check_scope(run, target)


def _push(
    run: Run, head: str, paths: tuple[str, ...], existing: Pull | None, result: Verdict
) -> Reply | None:
    operation = run.publication
    observed = candidate.branch_tip(run.root, run.destination_branch)
    if operation.pushing and operation.pushing == observed:
        operation.pushed, operation.pushing = observed, None
        records.save(run)
    expected = operation.pushed or operation.expected
    if observed != expected:
        raise DeliveryError("Unexpected remote branch tip. Inspect the branch before pushing.")
    if observed == head:
        operation.pushed = head
        return None
    _target(run)
    target = run.trusted or run.preview.target
    destination = f"{run.repository} · {run.destination_branch} → {target.base}"
    change = "create" if not expected else f"update {expected[:10]} to"
    question = (
        f"Push to {destination} ({change} {head})?\n"
        f"{', '.join(paths)}\n"
        f"{reference(run.preview, partial=result.partial)}"
    )
    evidence = gates.digest(
        run.id,
        operation.repository_id,
        run.destination_branch,
        head,
        expected,
        target.revision,
        run.preview.scope_digest,
        existing.node_id if existing else None,
        question,
    )
    if pending := gates.push(run, evidence, question):
        return pending
    _target(run)
    if existing:
        _match(run, github.read(existing.key), existing.head, result)
    if candidate.branch_tip(run.root, run.destination_branch) != expected:
        raise DeliveryError("The remote branch moved during approval. Reconcile it before pushing.")
    operation.pushing = head
    records.save(run)
    delivery_work.push(run, head, expected)
    if candidate.branch_tip(run.root, run.destination_branch) != head:
        raise DeliveryError("The push is unconfirmed. Resume to check the branch.")
    operation.pushed, operation.pushing = head, None
    records.save(run)
    return None


def _body(text: str) -> str:
    return text.replace("\r\n", "\n")


def _creation(head: str, body: str, draft: bool) -> str:
    return gates.digest(head, _body(body), draft)


def publish(run: Run, result: Verdict, paths: tuple[str, ...]) -> Reply:
    if run.preview.task.keep_open:
        result = result.model_copy(update={"partial": True})
    head = run.head
    target = run.trusted or run.preview.target
    repository = delivery_work.destination(run)
    operation = run.publication
    if (
        not head
        or not operation.repository_id
        or github.access(repository) != operation.repository_id
    ):
        raise DeliveryError("The approved GitHub repository is unavailable or changed.")
    check_commit_text(delivery_work.messages(run.checkout, target.revision, head))
    existing = github.read(run.pr) if run.pr else github.find(repository, run.destination_branch)
    if existing:
        if not run.pr and not operation.creating:
            raise DeliveryError(
                "Another PR appeared on the delivery branch. Check its destination."
            )
        expected = candidate.branch_tip(run.root, run.destination_branch)
        if not expected:
            raise DeliveryError("The PR branch disappeared. Check its owner.")
        if question := _readiness(run, existing, result):
            return question
        if run.feedback and existing.draft != run.feedback.draft:
            state = "draft" if existing.draft else "ready"
            if decision := gates.decide(
                run,
                "readiness",
                gates.digest(existing.node_id, existing.head, head, state),
                f"PR #{existing.key.number} is now {state}. "
                f"Continue corrections and keep it {state}?",
            ):
                return decision
            run.feedback.draft = existing.draft
        _match(run, existing, expected, result)
        if operation.creating:
            if operation.creating != _creation(existing.head, existing.body, existing.draft):
                raise DeliveryError(
                    "Cannot verify the previously requested PR. Inspect its head, body and state."
                )
            run.pr = existing.key
            operation.creating = None
            records.save(run)
    proposed = summary(run, result, paths, existing.body if existing else "")
    _closure(run, result, proposed, ())
    if pending := _push(run, head, paths, existing, result):
        return pending
    _target(run)
    if not existing:
        if run.pr:
            raise DeliveryError("The approved PR is unavailable.")
        if operation.creating:
            retry = gates.decide(
                run,
                "create-again",
                gates.digest(run.id, head),
                f"No PR found for {run.destination_branch} after interruption. Retry creation?",
            )
            if retry:
                return retry
        operation.creating = _creation(head, proposed, result.draft)
        records.save(run)
        run.pr = github.create(
            repository,
            operation.repository_id,
            run.destination_branch,
            target.base,
            title(run),
            proposed,
            draft=result.draft,
        )
        records.save(run)
    else:
        run.pr = existing.key
    current = github.read(run.pr)
    # The PR can briefly lag a verified branch push. Only wait for the known old
    # commit. An unfamiliar head or destination requires immediate attention.
    for delay in (0.4, 1.0):
        if (
            not existing
            or current.head == head
            or current.head != existing.head
            or current.state != "OPEN"
            or current.branch != run.destination_branch
            or current.base != target.base
        ):
            break
        time.sleep(delay)
        current = github.read(run.pr)
    _match(run, current, head, result)
    if operation.creating and _body(current.body) != _body(proposed):
        raise DeliveryError("The new PR content differs from the requested summary. Inspect it.")
    operation.creating = None
    if _body(current.body) != _body(proposed):
        if not existing or existing.body != current.body:
            raise DeliveryError("The PR text changed. Refresh before updating the summary.")
        operation.editing = gates.digest(proposed)
        records.save(run)
        _target(run)
        github.edit(current, proposed)
        current = github.read(run.pr)
        _match(run, current, head, result)
        if _body(current.body) != _body(proposed):
            raise DeliveryError("PR summary update is unconfirmed. Check the PR.")
    operation.editing = None
    keep_draft = result.draft or bool(run.feedback and run.feedback.draft)
    if current.draft and not keep_draft:
        if question := _readiness(run, current, result):
            return question
        _target(run)
        operation.promoting = True
        records.save(run)
        github.ready(current)
        current = github.read(run.pr)
        _match(run, current, head, result)
    if current.draft != keep_draft or _body(current.body) != _body(proposed):
        raise DeliveryError(
            f"Cannot confirm PR readiness and summary. Resume to recheck {current.url}."
        )
    # Preserve what the host has already done even when the target advances
    # before we can establish delivery of this candidate.
    operation.promoting = False
    operation.confirmed = current
    operation.covers_task = False
    operation.delivered = None
    records.save(run)
    _target(run)
    # A corrected draft may be marked ready later. The tracker action still
    # requires a live, non-draft PR at this exact verified commit.
    operation.covers_task = not result.partial and not result.draft
    operation.reviewed_base = (
        target.revision
        if run.preview.recipe.implementation_review
        and not result.draft
        and not result.incomplete_review
        else None
    )
    operation.delivered = datetime.now(UTC)
    records.save(run)
    choice = run.preview.recipe.pr_review
    records.pr_budget(current, choice)
    if current.draft and run.feedback and not result.draft:
        return Reply(
            kind="published",
            message=f"Updated draft {current.url}. PR review deferred until ready.",
        )
    if current.draft:
        return Reply(
            kind="parked",
            message=f"Draft shared at {current.url}. Resolve the dispute to continue.",
        )
    # Replaying this reply after a review must not claim it is still pending.
    message = f"Ready for review · {current.url}." + coordination.review_status_hint(run)
    return Reply(kind="published", message=message)
