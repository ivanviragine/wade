"""Create a planned member once and qualify the result in the chosen tracker."""

from __future__ import annotations

import time
from contextlib import closing
from pathlib import Path

from wade.git.checkout import snapshot
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import TaskKey
from wade.models.run import PlanItem, PlanOffer, PlanRun
from wade.models.task import Task, format_task_ref, parse_dependency_refs
from wade.providers import delivery as github
from wade.providers.clickup import ClickUpProvider
from wade.providers.github import GitHubProvider
from wade.providers.markdown import MarkdownIssueProvider
from wade.services import associations, delivery_preview, personal
from wade.services.continuity import task_key, task_scope
from wade.services.delivery import gates, plan_input
from wade.services.delivery.records import DeliveryError


def destination(plan: PlanRun) -> str:
    provider = plan.target.config.provider
    scope = task_scope(snapshot(plan.root).checkout, provider)
    if provider.name == ProviderID.CLICKUP:
        rules = personal.delivery_rules(plan.common, plan.target.config.exclude)
        if provider.settings["list_id"] in rules.lists:
            raise DeliveryError("The configured ClickUp list is excluded.")
        return f"ClickUp workspace {scope}, list {provider.settings['list_id']}"
    return f"{provider.name} {scope}"


def member_text(plan: PlanRun, item: PlanItem) -> str:
    assert plan.bundle
    return next(m.markdown for m in plan.bundle.plans if m.filename == item.filename)


def dependencies(plan: PlanRun, item: PlanItem) -> tuple[str, ...]:
    assert plan.publication
    return tuple(plan.publication.created[name].task_id for name in item.depends_on)


def _token(plan: PlanRun, item: PlanItem) -> str:
    return "WADE-" + gates.digest(plan.id, item.filename)[:24]


def body(plan: PlanRun, item: PlanItem) -> str:
    assert plan.bundle and plan.publication
    provider = plan.target.config.provider.name
    member = next(m for m in plan.bundle.plans if m.filename == item.filename)
    refs = tuple(format_task_ref(dep, provider) for dep in dependencies(plan, item))
    text = plan_input.task_body(member, item.base, refs)
    if parent := plan.publication.offer.parent:
        text += "\n\nPart of " + format_task_ref(parent.task_id, provider)
    token = _token(plan, item)
    # ClickUp converts Markdown to rich text and can drop HTML comments.
    marker = token if provider == ProviderID.CLICKUP else f"<!-- {token} -->"
    return text.replace("\r\n", "\n").replace("\r", "\n") + "\n\n" + marker


def clickup_task(plan: PlanRun, key: TaskKey) -> tuple[Task, str | None]:
    config = plan.target.config.provider
    with closing(ClickUpProvider(config)) as client:
        task, fact = client.resolve_task(key.task_id, time.monotonic() + 30)
    if not associations.permitted(
        fact, personal.delivery_rules(plan.common, plan.target.config.exclude)
    ):
        raise DeliveryError("The task or list is excluded or cannot be verified.")
    if fact.key != key or fact.list_id != config.settings["list_id"]:
        raise DeliveryError("The task belongs to a different ClickUp list. Check the destination.")
    return task, fact.custom_id


def create(plan: PlanRun, offer: PlanOffer, item: PlanItem) -> TaskKey:
    config = plan.target.config.provider
    content = body(plan, item)
    parent = offer.parent.task_id if offer.parent else None
    return create_in(
        plan.root,
        config,
        item.title,
        content,
        item.complexity,
        repository=offer.repository,
        repository_id=offer.repository_id,
        parent=parent,
    )


def create_in(
    root: Path,
    config: ProviderConfig,
    title: str,
    content: str,
    estimate: str,
    *,
    repository: str | None,
    repository_id: str | None,
    parent: str | None = None,
) -> TaskKey:
    """One create on an already confirmed destination. The caller verifies the result."""
    if config.name == ProviderID.GITHUB:
        assert repository and repository_id
        node = github.issue_identity(repository, parent)[0] if parent else None
        identity = github.create_issue(repository, repository_id, title, content, node)
    elif config.name == ProviderID.CLICKUP:
        with closing(ClickUpProvider(config)) as client:
            identity = client.create_planned(title, content, estimate, parent)
    else:
        file = MarkdownIssueProvider(config, project_root=root)
        identity = file.create_planned(title, content, estimate, parent).id
    return task_key(snapshot(root).checkout, config, identity)


def recover(plan: PlanRun, item: PlanItem) -> TaskKey | None:
    """Only a lost creation response needs a marker search, including closed tasks."""
    assert plan.publication
    config = plan.target.config.provider
    token = _token(plan, item)
    return find_in(plan.root, config, token, plan.publication.offer.repository)


def find_in(
    root: Path, config: ProviderConfig, token: str, repository: str | None
) -> TaskKey | None:
    """Search the original destination after a lost response, including closed tasks."""
    if config.name == ProviderID.GITHUB:
        results = GitHubProvider(config).find_tasks_by_body_marker(
            token, state=None, repository=repository
        )
    elif config.name == ProviderID.CLICKUP:
        with closing(ClickUpProvider(config)) as client:
            results = client.find_tasks_by_body_marker(token, state=None, include_subtasks=True)
    else:
        results = MarkdownIssueProvider(config, project_root=root).find_tasks_by_body_marker(
            token, state=None
        )
    if len(results) > 1:
        raise DeliveryError(f"Several tasks contain {token}. Check the tracker before continuing.")
    return task_key(snapshot(root).checkout, config, results[0].id) if results else None


def verify(
    plan: PlanRun, item: PlanItem, key: TaskKey, *, allow_edit: bool = False
) -> tuple[Task, str | None]:
    assert plan.publication
    offer = plan.publication.offer
    config = plan.target.config.provider
    if task_key(snapshot(plan.root).checkout, config, key.task_id) != key:
        raise DeliveryError("The tracker changed. Check the destination.")
    if config.name == ProviderID.CLICKUP:
        task, alias = clickup_task(plan, key)
    else:
        task, alias = delivery_preview.read_task(plan.root, config, key), None
    if item.existing:
        if (
            plan.task != key
            or delivery_preview.scope_digest(task, plan.requirements) != plan.scope_digest
        ):
            raise DeliveryError("The original issue changed. Revisit the plan.")
        return task, alias
    parent = task.parent_id
    if config.name == ProviderID.GITHUB and offer.parent:
        parent = github.issue_identity(key.scope, key.task_id)[1]
    if parent != (offer.parent.task_id if offer.parent else None):
        raise DeliveryError(f"Check the parent of task {task.id}.")
    if (previous := plan.accepted.get(item.filename)) and previous.task == key:
        if (
            not allow_edit
            and delivery_preview.scope_digest(task, previous.requirements) != previous.scope_digest
        ):
            raise DeliveryError("The task changed again. Review the latest brief.")
        return task, alias
    normalized = task.body.replace("\r\n", "\n").strip()
    expected = body(plan, item)
    if config.name == ProviderID.CLICKUP:
        # Rich-text conversion can reflow blank lines, not change the requirements.
        same = normalized.split() == expected.split()
    else:
        same = normalized == expected
    if (
        task.title != item.title
        or task.complexity != item.complexity
        or not same
        or tuple(parse_dependency_refs(normalized, config.name)["depends_on"])
        != dependencies(plan, item)
    ):
        raise DeliveryError(f"Check the title, estimate, parent and links on task {task.id}.")
    return task, alias
