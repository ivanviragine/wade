"""Create a single empty draft per approved task. Never promote or request review."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from wade.git import candidate, delivery_work
from wade.git.branch import scaffold_object
from wade.git.checkout import checkout_locations, origin_repository
from wade.git.delivery import origin_fingerprint
from wade.models.continuity import TaskKey
from wade.models.recipe import Scaffold
from wade.models.run import PlanItem, PlanRun, Pull, Run
from wade.models.task import TaskReference
from wade.providers import delivery as github
from wade.services import approval, delivery_preview
from wade.services.delivery import planned_tasks, publication, records
from wade.services.delivery.records import DeliveryError
from wade.utils.task_identity import encode_task_id


def lookup(
    path: Path, pr: int, branch: str | None, *, exact: bool
) -> tuple[Scaffold, TaskKey, Path] | None:
    """A planning draft has no checkout to resume until implementation starts."""
    root, common = checkout_locations(path)
    origin, repo = origin_fingerprint(root), origin_repository(root)
    for plan in records.plans(common):
        progress = plan.publication
        if (
            not progress
            or not progress.complete
            or plan.origin != origin
            or (exact and root != plan.root)
        ):
            continue
        for name, draft in progress.drafts.items():
            if (
                draft.pr.repository == repo
                and draft.pr.number == pr
                and (not branch or branch == draft.branch)
            ):
                delivery_preview.check_visibility(plan)
                return draft, progress.created[name], plan.root
    return None


def _validate(pr: Pull, branch: str, head: str, base: str, digest: str) -> None:
    if (
        pr.branch != branch
        or pr.head != head
        or pr.base != base
        or not pr.draft
        or pr.state != "OPEN"
        or pr.closing
        or publication.draft_digest(pr.body) != digest
    ):
        raise DeliveryError(
            "The planning draft or its target changed. Inspect the PR before continuing."
        )


def create(
    plan: PlanRun, item: PlanItem, task: TaskKey, continuation: str, *, recheck: Callable[[], None]
) -> None:
    progress = plan.publication
    assert progress and progress.offer.repository and progress.offer.repository_id
    repository = progress.offer.repository
    name = item.filename
    branch = "wade/" + encode_task_id(task.task_id)
    ref = TaskReference(provider=task.provider, task_id=task.task_id)
    body = publication.draft_body("Refs " + ref.label, planned_tasks.member_text(plan, item))
    head = progress.heads.get(name)
    existing = github.find(repository, branch)
    remote = candidate.branch_tip(plan.root, branch)
    operation = "draft " + name
    if (
        branch == item.base
        or (remote and remote != head)
        or (existing and progress.pending != operation)
    ):
        raise DeliveryError(f"Another branch or PR occupies {branch}. Inspect its owner.")
    if not head:
        head = scaffold_object(plan.root, item.revision, "chore: prepare work for " + ref.label)
        progress.heads[name] = head
        records.save(plan)
    if not remote:
        if existing or progress.pending == operation:
            raise DeliveryError(f"The draft branch {branch} disappeared. Inspect GitHub.")
        delivery_work.push_scaffold(plan.root, repository, branch, head)
        if candidate.branch_tip(plan.root, branch) != head:
            raise DeliveryError("The draft push is unconfirmed.")
    if not existing and progress.pending == operation:
        if not approval.confirm_action(
            f"No open draft for {branch} after interruption. Retry creation?", continuation
        ):
            raise DeliveryError("Draft creation paused.")
        recheck()
        planned_tasks.verify(plan, item, task)
        existing = github.find(repository, branch)
        if candidate.branch_tip(plan.root, branch) != head:
            raise DeliveryError("The draft branch changed during approval. Check the remote PR.")
    if not existing:
        progress.pending = operation
        records.save(plan)
        key = github.create(
            repository,
            progress.offer.repository_id,
            branch,
            item.base,
            "feat: " + publication.plain(item.title)[:230],
            body,
            draft=True,
        )
        existing = github.read(key)
    _validate(existing, branch, head, item.base, publication.draft_digest(body))
    progress.drafts[name] = Scaffold(
        pr=existing.key,
        repository_id=progress.offer.repository_id,
        node_id=existing.node_id,
        branch=branch,
        base=item.base,
        head=head,
        body_digest=publication.draft_digest(body),
    )
    progress.pending = None
    records.save(plan)


def attach(run: Run, pull: Pull | None) -> None:
    """Start a new delivery at the exact scaffold with the normal closing path."""
    draft = run.preview.scaffold
    if not draft:
        if pull:
            raise DeliveryError("An open PR already uses this branch. Use wade resume --pr NUMBER.")
        return
    if (
        not pull
        or pull.key != draft.pr
        or pull.node_id != draft.node_id
        or draft.repository_id != run.publication.repository_id
        or draft.branch != run.destination_branch
        or draft.base != run.preview.target.base
    ):
        raise DeliveryError(
            "Cannot verify the planning draft. Check the original repository and PR."
        )
    _validate(pull, draft.branch, draft.head, draft.base, draft.body_digest)
    if run.preview.plan:
        publication.check_draft_text(run.preview.plan.content)
    run.start = draft.head
    run.pr = draft.pr
    run.publication.expected = draft.head
    run.publication.confirmed = pull
