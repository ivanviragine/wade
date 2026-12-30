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
from wade.git.checkout import primary_checkout, snapshot
from wade.git.delivery import origin_fingerprint
from wade.models.activity import Exclusions
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import Checkout, TaskKey
from wade.models.recipe import (
    AcceptedPlan,
    DeliveryConfig,
    DeliveryTarget,
    PlanMatch,
    Preview,
    Requirements,
)
from wade.models.run import PlanRun
from wade.models.task import (
    Task,
    TaskState,
    format_task_ref,
    parse_dependency_refs,
    parse_task_refs,
)
from wade.providers import published
from wade.providers.clickup import ClickUpProvider
from wade.providers.github import GitHubProvider
from wade.providers.markdown import MarkdownIssueProvider, MarkdownProviderError
from wade.services import associations, personal, requirements
from wade.services.continuity import task_key, task_scope
from wade.services.delivery import plan_input, records, refresh
from wade.services.project_setup import preferred_settings, resolve_target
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


def scope_digest(task: Task, documents: Requirements = ()) -> str:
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
    digest = hashlib.sha256(
        task.model_dump_json(include={"id", "title", "body"}).encode()
    ).hexdigest()
    return requirements.version(digest, documents)


def read_task(
    root: Path, provider: ProviderConfig, key: TaskKey, *, rules: Exclusions | None = None
) -> Task:
    if rules and key.task_id in rules.tasks:
        raise ConfigError("This task is excluded by the project or personal settings.")
    try:
        if provider.name == ProviderID.GITHUB:
            task = GitHubProvider(provider).read_issue(key.scope, key.task_id)
        elif provider.name == ProviderID.CLICKUP:
            with closing(ClickUpProvider(provider)) as clickup:
                if rules and (rules.tasks or rules.lists):
                    task, fact = clickup.resolve_task(key.task_id, time.monotonic() + 30)
                    if not associations.permitted(fact, rules):
                        raise ConfigError("The task or list is excluded or cannot be verified.")
                else:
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


def task_warnings(place: Checkout, config: DeliveryConfig, task: Task) -> tuple[str, ...]:
    warnings = []
    provider = config.provider
    if task.state == TaskState.CLOSED:
        warnings.append(f"Task {task.id} is closed. Working on it will not reopen it.")
    rules = personal.delivery_rules(place.common_dir, config.exclude)
    for ref in parse_dependency_refs(task.body, provider.name)["depends_on"]:
        try:
            other = read_task(place.path, provider, task_key(place, provider, ref), rules=rules)
        except (ConfigError, ValueError, OSError):
            warnings.append(f"Cannot verify prerequisite {ref}.")
            continue
        if other.state != TaskState.CLOSED:
            warnings.append(f"Prerequisite {ref} is still open.")
    return tuple(warnings)


def choices(request: Preview) -> tuple[str, ...]:
    names = recipe_names(request.target.config)
    return (request.recipe.name, *(name for name in names if name != request.recipe.name))


def plan_links(plan: PlanRun) -> dict[TaskKey, str | None]:
    """Collect task identities from the whole bundle, including partial publications."""
    tasks = {record.task: record.custom_id for record in plan.accepted.values()}
    if plan.task:
        tasks[plan.task] = plan.custom_id
    if plan.publication:
        # Creation can succeed just before the read-back was interrupted.
        for key in plan.publication.created.values():
            tasks.setdefault(key, None)
    return tasks


def plan_bases(plan: PlanRun) -> set[str]:
    """A split bundle inherits exclusions from every participating base."""
    return {plan.target.base, *(item.base for item in plan.tasks)}


def plan_visible(plan: PlanRun, rules: Exclusions) -> bool | None:
    """Apply current filters to every task. None means that only the tracker can tell."""
    if plan.target.config.exclude:
        rules = personal.combine(rules, plan.target.config.exclude)
    tasks = plan_links(plan)
    if any(key.task_id in rules.tasks or alias in rules.tasks for key, alias in tasks.items()):
        return False
    if (rules.tasks or rules.lists) and any(key.provider == ProviderID.CLICKUP for key in tasks):
        # A plan alone cannot confirm the current custom ID or list.
        return None
    return True


def _check_task_file(path: Path, key: TaskKey, rules: Exclusions) -> None:
    if not personal.visible_file(primary_checkout(path), Path(key.scope), rules):
        raise ConfigError("The task file is excluded.")


def check_visibility(
    plan: PlanRun, *, extra: Exclusions | None = None, retire: bool = True
) -> None:
    """Withhold even recovery instructions until all saved task links are visible.

    `extra` holds filters that are not committed yet, for a page that already honors them.
    `retire` is explained in `resolve_target`.
    """
    tasks = plan_links(plan)
    if not tasks:
        return
    current = resolve_target(plan.root, explicit=plan.target.base, retire=retire)
    rules = personal.delivery_rules(plan.common, current.config.exclude)
    if extra:
        rules = personal.combine(rules, extra)
    # A split bundle is displayed as a whole. Respect every participating base.
    for base in plan_bases(plan) - {current.base}:
        if more := resolve_target(plan.root, explicit=base, retire=retire).config.exclude:
            rules = personal.combine(rules, more)
    for key, alias in tasks.items():
        if key.task_id in rules.tasks or alias in rules.tasks:
            raise ConfigError("A task in this plan is excluded.")
        if extra is not None and key.provider == ProviderID.MARKDOWN:
            _check_task_file(plan.root, key, rules)
        if key.provider == ProviderID.CLICKUP and (rules.lists or rules.tasks):
            read_task(plan.root, plan.target.config.provider, key, rules=rules)


def saved_plan(
    checkout: Checkout,
    task_id: str,
    explicit: DeliveryTarget | None,
    *,
    reuse: bool,
    extra: Exclusions | None = None,
    retire: bool = True,
) -> PlanMatch | None:
    """Look up the most recent decision for this task in the selected tracker.

    `retire` applies to every lookup here. With `extra`, each plan that supplies the answer, its
    draft PR or recovery steps has to be visible as a whole. Older plans stay out of it.
    """
    history = records.plans(checkout.common_dir)
    if not history:
        return None
    settings = (
        explicit.config
        if explicit
        else preferred_settings(primary_checkout(checkout.path), checkout.common_dir)
    )
    origin = origin_fingerprint(checkout.path)

    def matches(key: TaskKey, alias: str | None) -> bool:
        return task_id in (key.task_id, alias) and (
            not settings or task_key(checkout, settings.provider, key.task_id) == key
        )

    def shown(plan: PlanRun) -> None:
        if extra is not None:
            check_visibility(plan, extra=extra, retire=retire)

    for plan in history:
        if plan.origin != origin:
            continue
        progress = plan.publication
        if (
            progress
            and not progress.complete
            and (
                (progress.offer.parent and matches(progress.offer.parent, plan.custom_id))
                or any(matches(key, None) for key in progress.created.values())
                or any(matches(item.task, item.custom_id) for item in plan.accepted.values())
            )
        ):
            check_visibility(plan, extra=extra, retire=retire)
            raise ConfigError(f"Finish publication with wade plan --resume {plan.id} --publish.")
        for item in plan.accepted.values():
            if (not explicit or item.base_branch == explicit.base) and matches(
                item.task, item.custom_id
            ):
                shown(plan)
                scaffold = records.scaffold(history, origin, item.task, item.base_branch)
                for owner in history:
                    if (
                        scaffold
                        and owner.id != plan.id
                        and owner.publication
                        and scaffold in owner.publication.drafts.values()
                    ):
                        shown(owner)
                return PlanMatch(
                    task=item.task, base=item.base_branch, plan=item, scaffold=scaffold
                )
        if (
            progress
            and progress.offer.parent
            and (not explicit or plan.target.base == explicit.base)
            and matches(progress.offer.parent, plan.custom_id)
        ):
            # The split is not a plan for delivering the whole parent.
            shown(plan)
            return PlanMatch(task=progress.offer.parent, base=plan.target.base)
        if (
            reuse
            and not plan.inline
            and plan.task
            and plan.phase != "ready"
            and (not explicit or plan.target.base == explicit.base)
            and matches(plan.task, plan.custom_id)
            and (plan.bundle or plan_input.pending(plan) is not None)
        ):
            check_visibility(plan, extra=extra, retire=retire)
            raise ConfigError(
                f"A revised plan awaits review. Continue with wade plan --resume {plan.id}."
            )
    return None


def resolve_task(
    checkout: Checkout, config: DeliveryConfig, task_id: str, *, extra: Exclusions | None = None
) -> tuple[Task, TaskKey, str | None, str | None]:
    """Resolve aliases and verify the actual task and list before using their contents.

    `extra` holds filters that are not committed yet, for a page that already honors them.
    Such a page also withholds a task file that its task browser would not open.
    """
    key = task_key(checkout, config.provider, task_id)
    rules = personal.delivery_rules(checkout.common_dir, config.exclude)
    if extra is not None:
        rules = personal.combine(rules, extra)
        if key.provider == ProviderID.MARKDOWN:
            _check_task_file(checkout.path, key, rules)
    if task_id in rules.tasks:
        raise ConfigError("This task is excluded by the project or personal settings.")
    custom_id = list_id = None
    if key.provider == ProviderID.CLICKUP:
        try:
            with closing(ClickUpProvider(config.provider)) as clickup:
                task, fact = clickup.resolve_task(task_id, time.monotonic() + 30)
        except (APIError, httpx.HTTPError, KeyError, TypeError, ValidationError):
            raise ConfigError("Cannot verify this ClickUp task. Check its ID and access.") from None
        if not associations.permitted(fact, rules):
            raise ConfigError("The task or list is excluded or cannot be verified.")
        key = task_key(checkout, config.provider, task.id)
        custom_id, list_id = fact.custom_id, fact.list_id
    else:
        task = read_task(primary_checkout(checkout.path), config.provider, key)
    return task, key, custom_id, list_id


# A draft can change the work. The approved base decides what WADE may read, and where.
APPROVED = ("provider", "github_projects", "exclude", "knowledge")


def _trying(target: DeliveryTarget, draft: DeliveryConfig) -> DeliveryTarget:
    config = draft.model_copy(update={name: getattr(target.config, name) for name in APPROVED})
    return target.model_copy(update={"config": config})


def preview(
    path: Path,
    task_id: str,
    *,
    base: str | None = None,
    recipe: str | None = None,
    use_brief: bool = False,
    accepted: AcceptedPlan | None = None,
    plan_requested: bool = False,
    draft: DeliveryConfig | None = None,
    extra: Exclusions | None = None,
    listed: ProviderConfig | None = None,
    external: bool = False,
) -> Preview:
    """`draft` tries unsaved settings. Only the settings page passes one, to show the result.

    That page also passes the filters (`extra`) and tracker (`listed`) its task list goes by.
    """
    checkout = snapshot(path).checkout
    retire = draft is None
    explicit = (
        resolve_target(path, explicit=base, retire=retire, external=external)
        if base is not None
        else None
    )
    prior = (
        PlanMatch(task=accepted.task, base=accepted.base_branch, plan=accepted)
        if accepted
        else saved_plan(
            checkout,
            task_id,
            explicit,
            reuse=not (use_brief or plan_requested),
            extra=extra,
            retire=retire,
        )
    )
    target = explicit or resolve_target(
        path, plan_base=prior.base if prior else None, retire=retire, external=external
    )
    if (
        not accepted
        and not use_brief
        and not plan_requested
        and prior
        and prior.base == target.base
    ):
        accepted = prior.plan
    if draft:
        target = _trying(target, draft)
    config = target.config
    if listed and (listed.name, task_scope(checkout, listed)) != (
        config.provider.name,
        task_scope(checkout, config.provider),
    ):
        # The same ID can be another task there. Say so before reading it.
        raise ConfigError(
            f"origin/{target.base} uses another tracker than this checkout. "
            "Publish these settings there before trying a task."
        )
    task, key, custom_id, list_id = resolve_task(checkout, config, task_id, extra=extra)
    if listed and listed.name == ProviderID.CLICKUP and list_id != listed.settings.get("list_id"):
        # A ClickUp ID reaches every list in the workspace. The page only shows one of them.
        raise ConfigError("This task is not in the ClickUp list this checkout uses.")
    if (
        prior
        and (accepted or prior.scaffold or target.reason == "accepted plan")
        and prior.task != key
    ):
        raise ConfigError(
            "This plan belongs to a different task or tracker. Select the intended --base."
        )
    warnings = task_warnings(checkout, config, task)
    documents = requirements.read(path, target, task.body, extra=extra)
    digest = scope_digest(task, documents)
    change = ""
    if accepted and accepted.scope_digest != digest:
        saved = records.plan(checkout.common_dir, accepted.plan_id) if accepted.plan_id else None
        original = saved.brief if saved and saved.task == key else "Previously accepted brief"
        change = "\n".join(
            (
                "The task changed. Reuse its plan and repeat the required plan review?"
                if "plan_review" in config.project.required_reviews
                else "The task changed. Reuse its plan without previous review credit?",
                refresh.compare(original, f"{task.title}\n\n{task.body}"),
                requirements.changes(accepted.requirements, documents),
            )
        ).strip()
    if accepted and "plan_review" in config.project.required_reviews and not accepted.reviewed:
        raise ConfigError("This project requires plan review. Revisit the plan with wade plan.")
    resolved = resolve_recipe(
        config,
        task,
        explicit=recipe,
        has_plan=accepted is not None,
        use_brief=use_brief,
        plan_requested=plan_requested,
        estimate=accepted.estimate if accepted else None,
    )
    review = resolved.pr_review
    unavailable = []
    if not plan_requested and review and review.required and review.reviewers:
        if not checkout.repository:
            raise ConfigError("Required PR review needs a GitHub repository.")
        for name in review.reviewers:
            try:
                published.check_reviewers(checkout.repository, (name,))
            except ValueError:
                unavailable.append(name)
    return Preview(
        warnings=warnings,
        plan_change=change,
        unavailable_reviewers=tuple(unavailable),
        key=key,
        custom_id=custom_id,
        list_id=list_id,
        task=task,
        scope_digest=digest,
        requirements=documents,
        plan=accepted,
        scaffold=prior.scaffold if prior else None,
        target=target,
        recipe=resolved,
    )
