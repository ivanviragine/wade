"""Exact tasks behind the IDs on a page. An ID selects one and grants nothing."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterable
from functools import cache
from threading import Lock
from uuid import uuid4

from wade.config.loader import ConfigError
from wade.git.checkout import checkout_locations, snapshot
from wade.models.activity import Exclusions, Registration
from wade.models.cockpit import Click, Operation, Overview
from wade.models.cockpit_launch import Selected
from wade.models.config import ProviderID
from wade.models.run import PlanRun
from wade.services import (
    associations,
    cockpit_actions,
    daily_views,
    delivery_preview,
    personal,
    repo_groups,
)
from wade.services.delivery import planning
from wade.services.personal import PersonalError
from wade.services.project_setup import SETUP_ERRORS, resolve_target, target_exclusions

_KEEP = 1000
_CHANGED = "Work changed. Refresh this task first."


def place(repo: str | None, alias: str, *, mark: str | None = None) -> Registration:
    project = next((p for p in repo_groups.covered(repo) if p.alias == alias), None)
    if (
        not project
        or (mark is not None and mark != repo_groups.mark((project,)))
        or checkout_locations(project.root) != (project.root, project.common_dir)
    ):
        raise PersonalError("Repository or registration changed. Refresh and try again.")
    return project


def base_rules(project: Registration) -> Callable[[str], Exclusions]:
    """From the last fetch. An online read of one plan checks the bases again."""
    return cache(
        lambda base: target_exclusions(project.root, project.common_dir, base, offline=True)
    )


def plan_visible(
    plan: PlanRun, rules: Exclusions, base_rules: Callable[[str], Exclusions]
) -> bool | None:
    """What this computer knows. None leaves the answer to the tracker or a newer base."""
    unknown = False
    for base in delivery_preview.plan_bases(plan):
        try:
            rules = personal.combine(rules, base_rules(base))
        except SETUP_ERRORS:
            unknown = True
    visible = delivery_preview.plan_visible(plan, rules)
    return None if unknown and visible else visible


def saved_plan(project: Registration, plan_id: str, *, offline: bool) -> PlanRun:
    plan = planning.existing(project.root, plan_id)
    rules = personal.exclusions(project)
    visible = plan_visible(plan, rules, base_rules(project))
    if plan.root != project.root or visible is False:
        raise ConfigError("A task in this plan is excluded.")
    if offline:
        if not visible:
            raise ConfigError("Run wade ui online to check this plan against your filters.")
    else:
        delivery_preview.check_visibility(plan, extra=rules)
    return plan


class Offered:
    """Tasks that a page read by itself, beside the ones in Today. The oldest go first."""

    def __init__(self) -> None:
        self._tasks: OrderedDict[str, Selected] = OrderedDict()
        self._lock = Lock()

    def add(self, task: Selected) -> str:
        with self._lock:
            for name, known in self._tasks.items():
                if known == task:
                    self._tasks.move_to_end(name)
                    return name
            name = uuid4().hex
            self._tasks[name] = task
            if len(self._tasks) > _KEEP:
                self._tasks.popitem(last=False)
            return name

    def get(self, name: str) -> Selected | None:
        with self._lock:
            return self._tasks.get(name)


def _located(task: Selected) -> Selected:
    """A saved plan cannot say which ClickUp list its task is in now."""
    if not task.accepted or task.key.provider != ProviderID.CLICKUP:
        return task
    root = task.project.root
    _, key, custom_id, list_id = delivery_preview.resolve_task(
        snapshot(root).checkout, resolve_target(root).config, task.key.task_id
    )
    if key != task.key:
        raise PersonalError(_CHANGED)
    return task.model_copy(update={"custom_id": custom_id, "list_id": list_id})


def check(task: Selected) -> Selected:
    """The registration and the exclusions can be newer than the page."""
    project = task.project
    if personal.by_alias(project.alias) != project or checkout_locations(project.root) != (
        project.root,
        project.common_dir,
    ):
        raise PersonalError(_CHANGED)
    if task.plan:
        # A plan is shown or withheld as a whole, so an excluded sibling stops this task too.
        plan = saved_plan(project, task.plan, offline=False)
        if plan.updated != task.plan_updated:
            # Publishing it can add a draft PR that the page never showed.
            raise PersonalError("This plan changed. Read it again before starting.")
    task = _located(task)
    if not associations.allowed(
        task.key, task.custom_id, task.list_id, personal.exclusions(project)
    ):
        raise PersonalError("This task is excluded.")
    return task


def clicked(views: Iterable[Overview], name: str) -> Operation | None:
    """A button of this view, or of one that another tab still shows."""
    online = [view for view in views if not view.offline]
    if not online:
        return None
    try:
        op = cockpit_actions.select(online[0], Click(id=name), online[1:])
        cockpit_actions.verify(op)
    except ValueError:
        return None
    return op


def pick(offered: Offered, views: Iterable[Overview], name: str, kind: str) -> Selected:
    """A task from any page. Today's buttons say what they were offered for."""
    if found := offered.get(name):
        return check(found)
    op = clicked(views, name)
    if not op or op.control.kind != kind:
        raise PersonalError(_CHANGED)
    own = op.work.only(op.control.project) if op.work.parts else op.work
    task = own.task
    if not task:
        raise PersonalError(_CHANGED)
    row = op.work.local[op.control.row] if op.control.row is not None else None
    return Selected(
        project=op.work.registrations[op.control.project],
        key=task.key,
        custom_id=task.custom_id,
        list_id=task.list_id,
        subject=daily_views.subject(own),
        work=cockpit_actions.address(op.work),
        base=row.delivery.base if row and row.delivery else None,
    )
