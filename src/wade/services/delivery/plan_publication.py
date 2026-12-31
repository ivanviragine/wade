"""One approval covers an ordered bundle. Persist every external write independently."""

from __future__ import annotations

import subprocess
from graphlib import TopologicalSorter

import httpx

from wade.config.recipes import resolve_recipe
from wade.git import delivery_work
from wade.git.checkout import origin_repository, snapshot
from wade.git.delivery import origin_fingerprint
from wade.models.config import ProviderID
from wade.models.recipe import AcceptedPlan
from wade.models.run import (
    Authorization,
    PlanItem,
    PlanOffer,
    PlanPermission,
    PlanPublication,
    PlanRun,
)
from wade.models.task import Task, parse_dependency_refs
from wade.providers import delivery as github
from wade.providers.markdown import MarkdownProviderError
from wade.services import approval, delivery_preview, personal, requirements
from wade.services.continuity import task_scope
from wade.services.delivery import (
    gates,
    plan_drafts,
    planned_tasks,
    planning,
    publication,
    records,
)
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS, resolve_target
from wade.utils.filelock import file_lock
from wade.utils.http import APIError
from wade.utils.process import CommandError

_TRACKER_ERRORS = (
    APIError,
    httpx.HTTPError,
    CommandError,
    subprocess.TimeoutExpired,
    KeyError,
    TypeError,
)


def _repository(
    plan: PlanRun, drafts: bool, *, publishing: bool = False
) -> tuple[str | None, str | None]:
    if plan.target.config.provider.name != ProviderID.GITHUB and not drafts:
        return None, None
    repo = origin_repository(plan.root)
    if not repo or origin_fingerprint(plan.root) != plan.origin:
        raise DeliveryError("Check the original GitHub repository before publication.")
    if drafts and publishing:
        delivery_work.verify_destination(plan.root, repo)
    if plan.target.config.provider.name == ProviderID.GITHUB:
        identity = github.issue_repository(repo)
        if not drafts:
            return repo, identity
    return repo, github.access(repo) if publishing else github.identity(repo)


def permission(plan: PlanRun, limit: int, drafts: bool) -> PlanPermission:
    if not plan.recipe.plan_review:
        raise DeliveryError("Preapproved publication needs a reviewed plan. Use --publish instead.")
    repo, identity = _repository(plan, drafts)
    return PlanPermission(
        destination=_destination(plan, repo, drafts),
        repository_id=identity,
        base=plan.target.base,
        limit=limit,
        drafts=drafts,
    )


def _destination(plan: PlanRun, repository: str | None, drafts: bool) -> str:
    destination = planned_tasks.destination(plan)
    if drafts and plan.target.config.provider.name != ProviderID.GITHUB:
        destination += f", drafts in {repository}"
    return destination


def _original(plan: PlanRun, *, preview: bool = False) -> Task | None:
    if not plan.task:
        return None
    provider = plan.target.config.provider
    try:
        if provider.name == ProviderID.CLICKUP:
            task, _ = planned_tasks.clickup_task(plan, plan.task)
        else:
            task = delivery_preview.read_task(
                plan.root,
                provider,
                plan.task,
                rules=personal.delivery_rules(plan.common, plan.target.config.exclude),
            )
    except _TRACKER_ERRORS:
        raise DeliveryError("Cannot verify the original task. Check tracker access.") from None
    if not preview and delivery_preview.scope_digest(task, plan.requirements) != plan.scope_digest:
        raise DeliveryError("The original task changed. Revisit the plan before publishing.")
    return task


def _require_review(plan: PlanRun, base: str, drafts: bool, *, preview: bool = False) -> None:
    if not plan.recipe.plan_review:
        raise DeliveryError(f"{base} requires plan review. Choose a reviewed recipe.")
    if not preview and not planning.reviewed(plan):
        raise DeliveryError(
            f"{base} requires review of the updated plan. "
            f"Continue with {continuation(plan, drafts)}."
        )


def offer(plan: PlanRun, drafts: bool, *, preview: bool = False) -> PlanOffer:
    """Resolve each target and show the recipe the resulting task would select."""
    if plan.inline:
        raise DeliveryError("Continue the original delivery with " + planning.continuation(plan))
    if plan.publication:
        if drafts and not plan.publication.offer.drafts:
            raise DeliveryError("This publication was approved without drafts. Use wade implement.")
        if (
            not preview
            and plan.task
            and planning.update_brief(
                plan,
                resolve_target(plan.root, explicit=plan.target.base),
                continuation(plan, drafts),
            )
        ):
            assert plan.bundle
            plan.publication.offer = plan.publication.offer.model_copy(
                update={"content": gates.digest(plan.bundle.model_dump_json(), plan.scope_digest)}
            )
            planning.save_refresh(plan, continuation(plan, drafts))
        return plan.publication.offer
    if not plan.bundle or not plan.tasks:
        raise DeliveryError("Submit a plan before publishing it.")
    provider = plan.target.config.provider
    checkout = snapshot(plan.root).checkout
    repository, identity = _repository(plan, drafts)
    existing = plan.task if len(plan.tasks) == 1 else None
    parent = plan.task if len(plan.tasks) > 1 else None
    if (
        drafts
        and existing
        and (
            known := records.scaffold(
                records.plans(plan.common), plan.origin, existing, plan.target.base
            )
        )
    ):
        raise DeliveryError(
            f"Draft #{known.pr.number} already exists. Use wade implement with the new plan."
        )
    source = resolve_target(plan.root, explicit=plan.target.base)
    if not preview:
        planning.update_brief(plan, source, continuation(plan, drafts))
        planning.check_documents(plan, source, continuation(plan, drafts))
    task = _original(plan, preview=preview)
    if source.config_digest != plan.target.config_digest or not delivery_work.ancestor(
        plan.root, plan.target.revision, source.revision
    ):
        raise DeliveryError("The planning base changed. Revisit the plan before publishing.")
    targets = {source.base: source}
    for base in sorted({item.base for item in plan.tasks} - {source.base}):
        targets[base] = resolve_target(plan.root, explicit=base)
        if not preview:
            planning.check_documents(plan, targets[base], continuation(plan, drafts))
    by_name = {item.filename: item for item in plan.tasks}
    items = []
    for name in TopologicalSorter(
        {name: item.depends_on for name, item in by_name.items()}
    ).static_order():
        proposal = by_name[name]
        target = targets[proposal.base]
        config = target.config
        if (
            config.provider.name != provider.name
            or task_scope(checkout, config.provider) != task_scope(checkout, provider)
            or (
                provider.name == ProviderID.CLICKUP
                and config.provider.settings.get("list_id") != provider.settings.get("list_id")
            )
        ):
            raise DeliveryError(
                f"{proposal.base} uses a different tracker. Check the publication destination."
            )
        if "plan_review" in config.project.required_reviews:
            _require_review(plan, proposal.base, drafts, preview=preview)
        if len(proposal.title) > 256:
            raise DeliveryError(f"Shorten the task title in {name} before publishing.")
        estimate = task.complexity if task and existing and task.complexity else proposal.complexity
        recipe = resolve_recipe(config, None, estimate=estimate, has_plan=True)
        content = next(m.markdown for m in plan.bundle.plans if m.filename == name)
        if not existing and parse_dependency_refs(content, provider.name)["depends_on"]:
            raise DeliveryError(
                f"Replace the tracker dependency line in {name} with prerequisite filenames "
                "under ## Depends On before publishing."
            )
        if drafts:
            publication.draft_body("Planned work", content)
        items.append(
            PlanItem(
                **proposal.model_dump(exclude={"complexity"}),
                complexity=estimate,
                recipe=recipe.name,
                existing=existing,
                revision=target.revision,
                config_digest=target.config_digest,
            )
        )
    return PlanOffer(
        destination=_destination(plan, repository, drafts),
        repository=repository,
        repository_id=identity,
        parent=parent,
        tasks=tuple(items),
        drafts=drafts,
        content=gates.digest(plan.bundle.model_dump_json(), plan.scope_digest),
    )


def continuation(plan: PlanRun, drafts: bool) -> str:
    return planning.continuation(plan) + " --publish" + (" --drafts" if drafts else "")


def _authorized(plan: PlanRun, request: PlanOffer, *, require_confirmation: bool) -> bool:
    limit = plan.permission
    bounded = (
        limit
        and request.destination == limit.destination
        and limit.repository_id == request.repository_id
        and len(request.tasks) <= limit.limit
        and all(item.base == limit.base for item in request.tasks)
        and limit.drafts == request.drafts
    )
    action = (
        "Reuse the existing issue"
        if request.tasks[0].existing
        else f"Create {len(request.tasks)} tasks"
    )
    if request.parent:
        action += f" under {request.parent.task_id} and leave the parent open"
    drafts = "push empty branches and open draft PRs" if request.drafts else "no branches or PRs"
    detail = f"{action} in {request.destination} with these links and targets, {drafts}?"
    plain = (
        "Publish this plan on its existing task"
        if request.tasks[0].existing
        else f"Create {len(request.tasks)} tasks"
        if len(request.tasks) > 1
        else "Create this task"
    )
    if request.parent:
        plain += f" under {request.parent.task_id}"
    plain += f" in {request.destination}? " + (
        "WADE also opens a draft PR for each one, on an empty branch."
        if request.drafts
        else "No branch or PR is opened."
    )
    if request.drafts and request.repository:
        text = "\n".join(planned_tasks.member_text(plan, item) for item in request.tasks)
        issues = publication.closures(request.repository, text)
        if issues:
            original = request.parent or request.tasks[0].existing
            reference = (
                f"Refs #{original.task_id}"
                if original and original.provider == ProviderID.GITHUB
                else ""
            )
            note = publication.effects(issues, reference, request.repository)
            detail += " " + note
            plain += " " + note
            require_confirmation = True
    if (require_confirmation or not bounded) and not approval.confirm_action(
        approval.bound(detail, request.model_dump_json()), continuation(plan, request.drafts), plain
    ):
        return False
    plan.approvals.append(
        Authorization(
            action="publish-plan",
            description=detail,
            evidence=gates.digest(request.model_dump_json()),
        )
    )
    return True


def _current(plan: PlanRun, request: PlanOffer) -> None:
    """Keep a retry on the approved branches, including when a teammate merged first."""
    if (
        not plan.bundle
        or gates.digest(plan.bundle.model_dump_json(), plan.scope_digest) != request.content
    ):
        raise DeliveryError("The saved proposal changed. Review the plan before continuing.")
    if (
        origin_fingerprint(plan.root) != plan.origin
        or _repository(plan, request.drafts, publishing=True)
        != (request.repository, request.repository_id)
        or _destination(plan, request.repository, request.drafts) != request.destination
    ):
        raise DeliveryError("The approved publication destination changed.")
    _original(plan)
    targets = {item.base: (item.config_digest, item.revision) for item in request.tasks}
    targets.setdefault(plan.target.base, (plan.target.config_digest, plan.target.revision))
    required_by = None
    for branch, (digest, before) in targets.items():
        target = resolve_target(plan.root, explicit=branch)
        planning.check_documents(plan, target, continuation(plan, request.drafts))
        if target.config_digest != digest or not delivery_work.ancestor(
            plan.root, before, target.revision
        ):
            raise DeliveryError(f"The rules or history of {branch} changed. Verify the target.")
        if "plan_review" in target.config.project.required_reviews:
            required_by = branch
    # Any refreshed document can change the scope of the same bundle.
    if required_by:
        _require_review(plan, required_by, request.drafts)


def _publish_member(plan: PlanRun, item: PlanItem, command: str) -> None:
    progress = plan.publication
    assert progress
    name = item.filename
    key = progress.created.get(name) or item.existing
    if key is None and progress.pending == "task " + name:
        key = planned_tasks.recover(plan, item)
        if not key:
            if not approval.confirm_action(
                f"No match for {name} after interruption. Check the tracker. Retry creation?",
                command,
            ):
                raise DeliveryError("Task creation paused.")
            _current(plan, progress.offer)
            key = planned_tasks.recover(plan, item)
    if key is None:
        progress.pending = "task " + name
        records.save(plan)
        key = planned_tasks.create(plan, progress.offer, item)
    if name not in progress.created:
        progress.created[name] = key
        progress.pending = None
        records.save(plan)
    task, alias = planned_tasks.verify(plan, item, key, allow_edit=True)
    member = next(entry for entry in plan.tasks if entry.filename == name)
    documents = plan.requirements if item.existing else member.requirements
    previous = plan.accepted.get(name)
    scope = delivery_preview.scope_digest(task, documents)
    if previous:
        if previous.task != key:
            raise DeliveryError(f"The task for {name} changed identity.")
        if not item.existing:
            # A prior retry can have accepted a new set of links on this child.
            documents = requirements.read(
                plan.root, resolve_target(plan.root, explicit=item.base), task.body
            )
            scope = delivery_preview.scope_digest(task, documents)
        edited = delivery_preview.scope_digest(task, previous.requirements) != previous.scope_digest
        if not item.existing and (
            edited or (documents != member.requirements and previous.scope_digest != scope)
        ):
            if not approval.confirm_action(
                f"Task {task.id} changed.\n{task.title}\n{task.body}\nKeep the plan for this task?",
                command,
            ):
                raise DeliveryError("The previous plan is preserved.")
            current, _ = planned_tasks.verify(plan, item, key, allow_edit=True)
            if delivery_preview.scope_digest(current, documents) != scope:
                raise DeliveryError("The task changed again. Review the latest brief.")
    plan.accepted[name] = AcceptedPlan(
        task=key,
        custom_id=alias,
        scope_digest=scope,
        requirements=documents,
        plan_id=plan.id,
        base_branch=item.base,
        content=planned_tasks.member_text(plan, item),
        estimate=item.complexity,
        reviewed=planning.reviewed(plan)
        and (previous is None or (previous.reviewed and previous.scope_digest == scope)),
    )
    records.save(plan)
    if progress.offer.drafts and name not in progress.drafts:
        plan_drafts.create(plan, item, key, command, recheck=lambda: _current(plan, progress.offer))


def publish(plan: PlanRun, request: PlanOffer, *, require_confirmation: bool = False) -> bool:
    """An offer that was already approved continues. A new one can need a click even so."""
    if plan.inline or plan.phase != "ready":
        raise DeliveryError("Finish reviewing the standalone plan before publishing.")
    if plan.publication and plan.publication.complete:
        return True
    command = continuation(plan, request.drafts)
    try:
        if not plan.publication and not _authorized(
            plan, request, require_confirmation=require_confirmation
        ):
            return False
        if not plan.publication and request != offer(plan, request.drafts):
            raise DeliveryError("The publication preview changed during approval.")
        _current(plan, request)
        with file_lock(plan.common / ".wade" / plan.id, create_parent=False):
            saved = planning.existing(plan.root, plan.id)
            if saved.updated != plan.updated or records.controller_alive(saved):
                raise DeliveryError(
                    "The plan changed or is in use. Check progress before retrying."
                )
            records.own(plan)
            plan.publication = plan.publication or PlanPublication(offer=request)
            records.save(plan)
        # Reserve the controller once. No provider calls or questions under a file lock.
        try:
            for item in request.tasks:
                _publish_member(plan, item, command)
            plan.publication.complete = True
        finally:
            plan.controller = None
            records.save(plan)
    except _TRACKER_ERRORS:
        raise DeliveryError(f"Cannot confirm the tracker result. Resume with {command}.") from None
    except (*SETUP_ERRORS, MarkdownProviderError) as exc:
        raise DeliveryError(f"{exc} Resume with {command}.") from exc
    return True
