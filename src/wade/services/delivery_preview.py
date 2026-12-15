"""Resolve a delivery request without starting a writer or granting permissions."""

from __future__ import annotations

import hashlib
import subprocess
import time
from contextlib import closing
from pathlib import Path

import httpx
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.config.recipes import recipe_names, resolve_recipe
from wade.git.checkout import checkout_locations, primary_checkout, snapshot
from wade.git.delivery import origin_fingerprint
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import TaskKey
from wade.models.recipe import AcceptedPlan, Preview
from wade.models.task import Task, TaskState, format_task_ref, parse_task_refs
from wade.providers.clickup import ClickUpProvider
from wade.providers.github import GitHubProvider
from wade.providers.markdown import MarkdownIssueProvider, MarkdownProviderError
from wade.services.continuity import task_key
from wade.services.delivery import records
from wade.services.project_setup import resolve_target
from wade.utils.http import APIError
from wade.utils.markdown import MarkdownStructureError, scan_markdown_structure
from wade.utils.process import CommandError


def _downstream(line: str) -> bool:
    """Ignore only a list of links in the exact form produced by WADE."""
    prefix = "**Blocks:** "
    if not line.startswith(prefix):
        return False
    text = line.removeprefix(prefix)
    return bool(text) and any(
        ", ".join(format_task_ref(item, provider) for item in parse_task_refs(text, provider))
        == text
        for provider in ProviderID
    )


def scope_digest(task: Task) -> str:
    """A relabel or status change alone does not rewrite the task's brief."""
    task = task.model_copy(update={"body": task.body.rstrip()})
    if "<!-- wade:deps:start -->" in task.body:
        try:
            block = scan_markdown_structure(task.body).owned("deps")
        except MarkdownStructureError:
            block = None  # Preserve ambiguous content as requirements.
        if block:
            body = task.body
            inside = body[block.start : block.end].splitlines()[1:-1]
            # Disregard only the generated list of downstream links. Preserve
            # prerequisite links and any free-form text in the managed block.
            kept = [s for s in inside if not _downstream(s)]
            if "\n".join(kept).strip() == "## Dependencies":
                kept = []
            body = "\n\n".join(
                s
                for s in (
                    body[: block.start].rstrip(),
                    "\n".join(kept).strip(),
                    body[block.end :].lstrip(),
                )
                if s
            )
            task = task.model_copy(update={"body": body})
    return hashlib.sha256(
        task.model_dump_json(include={"id", "title", "body"}).encode()
    ).hexdigest()


def read_task(root: Path, provider: ProviderConfig, key: TaskKey) -> Task:
    try:
        if provider.name == ProviderID.GITHUB:
            task = GitHubProvider(provider).read_issue(key.scope, key.task_id)
        elif provider.name == ProviderID.CLICKUP:
            with closing(ClickUpProvider(provider)) as clickup:
                task = clickup.read_workspace_task(key.task_id)
        else:
            task = MarkdownIssueProvider(provider, project_root=root).read_task(key.task_id)
    except (
        APIError,
        CommandError,
        httpx.HTTPError,
        MarkdownProviderError,
        KeyError,
        TypeError,
        ValidationError,
        subprocess.TimeoutExpired,
    ) as exc:
        raise ConfigError(
            f"Cannot read {key.provider} task {key.task_id!r}. Check the ID, connection and access."
        ) from exc
    if task.id != key.task_id:
        raise ConfigError(f"{key.provider} returned a different task ID. Refresh the task.")
    return task


def choices(request: Preview) -> tuple[str, ...]:
    names = recipe_names(request.target.config)
    return (request.recipe.name, *(name for name in names if name != request.recipe.name))


def saved_plan(path: Path, task_id: str) -> AcceptedPlan | None:
    """Reuse a reviewed local choice across linked worktrees, never across origins."""
    _, common = checkout_locations(path)
    for plan in records.plans(common):
        for item in plan.accepted.values():
            if item.task.task_id != task_id and not (
                item.task == plan.task and task_id == plan.custom_id
            ):
                continue
            if plan.origin == origin_fingerprint(path):
                return item
    return None


def preview(
    path: Path,
    task_id: str,
    *,
    base: str | None = None,
    recipe: str | None = None,
    use_brief: bool = False,
    accepted: AcceptedPlan | None = None,
    plan_requested: bool = False,
) -> Preview:
    prior = accepted or saved_plan(path, task_id)
    target = resolve_target(path, explicit=base, plan_base=prior.base_branch if prior else None)
    if (
        not accepted
        and not use_brief
        and not plan_requested
        and prior
        and prior.base_branch == target.base
    ):
        accepted = prior
    config = target.config
    checkout = snapshot(path).checkout
    key = task_key(checkout, config.provider, task_id)
    custom_id = list_id = None
    if key.provider == ProviderID.CLICKUP:
        try:
            with closing(ClickUpProvider(config.provider)) as clickup:
                task, fact = clickup.resolve_task(task_id, time.monotonic() + 30)
        except (APIError, httpx.HTTPError, KeyError, TypeError, ValidationError):
            raise ConfigError("Cannot verify this ClickUp task. Check its ID and access.") from None
        key = task_key(checkout, config.provider, task.id)
        custom_id, list_id = fact.custom_id, fact.list_id
    else:
        task = read_task(primary_checkout(path), config.provider, key)
    if accepted and accepted.task != key:
        raise ConfigError("This plan belongs to a different task or tracker.")
    if task.state == TaskState.CLOSED:
        raise ConfigError(f"Task {task_id!r} is closed. Check its status before implementation.")
    digest = scope_digest(task)
    if accepted and accepted.scope_digest != digest:
        raise ConfigError(
            "The task changed after plan acceptance. Revisit it with wade plan --issue "
            f"{task_id} or use --use-brief for the current requirements."
        )
    if accepted and "plan_review" in config.project.required_reviews and not accepted.reviewed:
        raise ConfigError("This project requires plan review. Revisit the plan with wade plan.")
    return Preview(
        key=key,
        custom_id=custom_id,
        list_id=list_id,
        task=task,
        scope_digest=digest,
        plan=accepted,
        target=target,
        recipe=resolve_recipe(
            config,
            task,
            explicit=recipe,
            has_plan=accepted is not None,
            use_brief=use_brief,
            plan_requested=plan_requested,
        ),
    )
