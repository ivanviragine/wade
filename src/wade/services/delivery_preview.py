"""Resolve a delivery request without starting a writer or granting permissions."""

from __future__ import annotations

import hashlib
from contextlib import closing
from pathlib import Path

import httpx

from wade.config.loader import ConfigError
from wade.config.recipes import resolve_recipe
from wade.git.checkout import primary_checkout, snapshot
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import TaskKey
from wade.models.recipe import AcceptedPlan, Preview
from wade.models.skill import SkillSource
from wade.models.task import Task, TaskState
from wade.providers.clickup import ClickUpProvider
from wade.providers.github import GitHubProvider
from wade.providers.markdown import MarkdownIssueProvider, MarkdownProviderError
from wade.services.continuity import task_key
from wade.services.project_setup import resolve_target
from wade.skills.catalog import BUILTIN_METHODOLOGY_SKILLS
from wade.utils.http import APIError
from wade.utils.process import CommandError


def scope_digest(task: Task) -> str:
    """A relabel or status change alone does not rewrite the task's brief."""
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
    except (APIError, CommandError, httpx.HTTPError, MarkdownProviderError) as exc:
        raise ConfigError(
            f"Cannot read {key.provider} task {key.task_id!r}. Check the ID, connection and access."
        ) from exc
    if task.id != key.task_id:
        raise ConfigError(f"{key.provider} returned a different task ID. Refresh the task.")
    return task


def preview(
    path: Path,
    task_id: str,
    *,
    base: str | None = None,
    recipe: str | None = None,
    use_brief: bool = False,
    accepted: AcceptedPlan | None = None,
) -> Preview:
    target = resolve_target(
        path, explicit=base, plan_base=accepted.base_branch if accepted else None
    )
    config = target.config
    for _, method in config.methods:
        if method.source == SkillSource.BUILTIN and method.value not in BUILTIN_METHODOLOGY_SKILLS:
            raise ConfigError(f"Unknown built-in method {method.canonical!r}.")
    checkout = snapshot(path).checkout
    key = task_key(checkout, config.provider, task_id)
    if accepted and accepted.task != key:
        raise ConfigError("This plan belongs to a different task or tracker.")
    task = read_task(primary_checkout(path), config.provider, key)
    if task.state == TaskState.CLOSED:
        raise ConfigError(f"Task {task_id!r} is closed. Check its status before implementation.")
    digest = scope_digest(task)
    if accepted and accepted.scope_digest != digest:
        raise ConfigError(
            "The task changed after plan acceptance. Revisit the plan before starting."
        )
    return Preview(
        key=key,
        task=task,
        scope_digest=digest,
        plan=accepted,
        target=target,
        recipe=resolve_recipe(
            config, task, explicit=recipe, has_plan=accepted is not None, use_brief=use_brief
        ),
    )
