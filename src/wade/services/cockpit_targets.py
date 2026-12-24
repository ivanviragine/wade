"""Exact tasks behind the IDs on a page. An ID selects one and grants nothing."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
from threading import Lock
from uuid import uuid4

from wade.git.checkout import checkout_locations, snapshot
from wade.models.activity import Registration
from wade.models.cockpit import Click, Operation, Overview
from wade.models.cockpit_launch import Selected
from wade.models.config import ProviderID
from wade.services import (
    associations,
    cockpit_actions,
    daily,
    daily_views,
    delivery_preview,
    personal,
)
from wade.services.personal import PersonalError
from wade.services.project_setup import resolve_target

_KEEP = 1000
_CHANGED = "Work changed. Refresh this task first."


def places(repo: str | None) -> tuple[Registration, ...]:
    return (daily.selection(repo),) if repo else personal.registry().projects


def place(repo: str | None, alias: str) -> Registration:
    project = next((p for p in places(repo) if p.alias == alias), None)
    if not project or checkout_locations(project.root) != (project.root, project.common_dir):
        raise PersonalError("Project or registration changed. Refresh and try again.")
    return project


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
    task = op.work.task if op else None
    if not op or not task or op.control.kind != kind:
        raise PersonalError(_CHANGED)
    row = op.work.local[op.control.row] if op.control.row is not None else None
    return Selected(
        project=op.work.registrations[op.control.project],
        key=task.key,
        custom_id=task.custom_id,
        list_id=task.list_id,
        subject=daily_views.subject(op.work),
        work=cockpit_actions.address(op.work),
        base=row.delivery.base if row and row.delivery else None,
    )
