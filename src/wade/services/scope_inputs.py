"""Read the current agreement and visible work. No delivery or writer is started."""

from __future__ import annotations

import json
from pathlib import Path

from crossby.models.ai import AIToolID
from pydantic import BaseModel, Field

from wade.config.recipes import parse_settings
from wade.git import candidate, scope
from wade.git.checkout import is_github_repository, primary_checkout, snapshot
from wade.git.delivery import origin_fingerprint, project_file, remote_target
from wade.models.activity import Exclusions
from wade.models.config import ProviderID, Tracker
from wade.models.continuity import Checkout, TaskKey
from wade.models.recipe import DeliveryConfig, ModelChoice, Participant, ReferenceBase
from wade.models.scope import ScopeCheck
from wade.models.task import Complexity, TaskState
from wade.services import associations, delivery_preview, personal, project_setup, requirements
from wade.services.delivery import gates, records
from wade.utils.templates import load_prompt_template


class Destination(BaseModel):
    config: DeliveryConfig
    root: Path


class Evidence(Destination):
    check: ScopeCheck
    prompt: str = Field(exclude=True, repr=False)
    patch: bytes = Field(b"", exclude=True, repr=False)
    timeout_seconds: float = 900
    inspection_range: str | None = None


def _base(place: Checkout, root: Path, base: str | None, plan_base: str | None) -> ReferenceBase:
    project = personal.registration(place.common_dir)
    if not project or project_setup.preferred_settings(root, place.common_dir):
        return project_setup.resolve_target(root, explicit=base, plan_base=plan_base)
    # A personal registration can read a brief without enabling project delivery.
    _, name, revision = remote_target(root, base or plan_base)
    config = project_file(root, revision)
    if config is not None:
        settings = parse_settings(config)
    else:
        tracker = project.provider
        if not tracker and is_github_repository(place.repository):
            tracker = Tracker()
        if not tracker:
            raise ValueError("Connect a tracker with wade repo add first.")
        settings = DeliveryConfig(version=3, provider=tracker)
    return ReferenceBase(base=name, revision=revision, config=settings)


def _visible(
    place: Checkout, root: Path, target: ReferenceBase
) -> tuple[ReferenceBase, Exclusions]:
    config = target.config
    visible = personal.project_exclusions(root, personal.delivery_rules(place.common_dir, None))
    rules = personal.combine(visible, config.exclude) if config.exclude else visible
    if not personal.observes(place, rules):
        raise ValueError("The checkout is excluded.")
    config = config.model_copy(update={"exclude": rules})
    return target.model_copy(update={"config": config}), visible


def _destination(config: DeliveryConfig, key: TaskKey, list_id: str | None) -> tuple[Tracker, str]:
    tracker = config.provider
    if key.provider == ProviderID.CLICKUP:
        if not list_id:
            raise ValueError("Cannot verify the task's ClickUp list.")
        tracker = tracker.model_copy(update={"settings": {**tracker.settings, "list_id": list_id}})
        destination = f"ClickUp workspace {key.scope}, list {list_id}"
    else:
        destination = f"{key.provider} {key.scope}"
    return tracker, destination


def readback(place: Checkout, check: ScopeCheck) -> Destination:
    """A closed or revised brief need not block verification of a previous write."""
    root = primary_checkout(place.path)
    target, _ = _visible(place, root, _base(place, root, check.base, None))
    _, key, _, list_id = delivery_preview.resolve_task(place, target.config, check.task.task_id)
    tracker, where = _destination(target.config, key, list_id)
    if key != check.task or where != check.destination or origin_fingerprint(root) != check.origin:
        raise ValueError("Tracker or origin changed. Verify the original follow-up manually.")
    return Destination(root=root, config=target.config.model_copy(update={"provider": tracker}))


def inspect(
    path: Path, task_id: str | None, base: str | None, tool: AIToolID | None = None
) -> Evidence:
    state = snapshot(path)
    place = state.checkout
    root = primary_checkout(place.path)
    run = next(
        (
            r
            for r in records.history(place.common_dir)
            if (r.checkout, r.branch) == (place.path, place.branch)
        ),
        None,
    )
    link = associations.current(place)
    linked = link.task.key if link and link.task else None
    if run:
        candidate.verify_source(run)
        if linked and linked != run.preview.key:
            raise ValueError("This branch and delivery are linked to different tasks.")
        if base and base != run.preview.target.base:
            raise ValueError("This delivery has a different base. Check the current branch.")
        base = run.preview.target.base
        linked = run.preview.key
    identity = task_id or (linked.task_id if linked else None)
    if not identity:
        raise ValueError("Supply a task ID or use wade link in this checkout.")
    explicit = (
        project_setup.resolve_target(root, explicit=base)
        if base and not run and records.plans(place.common_dir)
        else None
    )
    prior = delivery_preview.saved_plan(place, identity, explicit, reuse=True) if not run else None
    target = explicit or _base(place, root, base, prior.base if prior else None)
    target, visible = _visible(place, root, target)
    config = target.config
    rules = config.exclude
    assert rules is not None
    task, key, alias, list_id = delivery_preview.resolve_task(place, config, identity)
    if (linked and linked != key) or (prior and prior.task != key):
        raise ValueError("The checkout is linked to a different task. Check wade status.")
    if task.state == TaskState.CLOSED:
        raise ValueError("This task is closed. Check its current status.")
    documents = requirements.read(root, target, task.body)
    digest = delivery_preview.scope_digest(task, documents)
    plan = run.preview.plan if run else prior.plan if prior and prior.base == target.base else None
    if (run and run.preview.scope_digest != digest) or (plan and plan.scope_digest != digest):
        raise ValueError("The agreed scope changed. Revisit the plan or resume the delivery first.")
    tracker, destination = _destination(config, key, list_id)
    # The Markdown task store may contain other people's tasks. Omit the same path
    # in linked checkouts, including when this command itself appends an issue.
    tracker_file = None
    if key.provider == ProviderID.MARKDOWN and Path(key.scope).is_relative_to(root):
        tracker_file = Path(key.scope).relative_to(root).as_posix()
    changes = scope.compare(
        state,
        target.revision,
        lambda name: personal.included(name, rules),
        tracker_file=tracker_file,
    )
    reviewer = None
    if run and not tool:
        choice = run.preview.recipe.implementation_review
        reviewer = (choice and choice.reviewer) or run.preview.recipe.writer
    elif selected := tool or config.ai.default_tool:
        model = config.models.get(selected, {}).get(
            task.complexity or Complexity.MEDIUM, ModelChoice()
        )
        reviewer = Participant(tool=selected, model=model.model, effort=model.effort)
    prompt = "\n\n".join(
        (
            load_prompt_template("scope-check.md"),
            requirements.material(task.title + "\n\n" + task.body, documents),
            plan.content if plan else "",
            f"Changes against {target.base} at fork {changes.base}. "
            f"Partial evidence: {changes.partial}.",
            "Visible files: " + json.dumps(changes.paths, ensure_ascii=False),
            changes.excerpt,
        )
    )
    agreement = gates.digest(
        key, alias, origin_fingerprint(root), tracker, digest, linked, plan, target.base, rules
    )
    check = ScopeCheck(
        checkout=place,
        origin=origin_fingerprint(root),
        task=key,
        title=task.title,
        base=target.base,
        paths=changes.paths,
        documents=tuple(map(requirements.summary, documents)),
        partial=changes.partial or any(doc.gap for doc in documents),
        reviewer=reviewer,
        destination=destination,
        list_id=list_id,
        inputs=gates.digest(place, agreement, prompt, changes.paths, changes.digest),
        visibility=gates.digest(visible),
        local=scope.local_stamp(state, changes.paths),
    )
    return Evidence(
        check=check,
        config=config.model_copy(update={"provider": tracker}),
        prompt=prompt,
        patch=changes.patch,
        timeout_seconds=run.preview.recipe.helper_timeout_seconds
        if run
        else config.recipes.defaults.helper_timeout_seconds or 900,
        inspection_range=f"{changes.base}..{place.head}" if place.head else None,
        root=root,
    )
