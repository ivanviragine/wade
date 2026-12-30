"""Work with the project's tracker without starting or approving a delivery."""

from __future__ import annotations

import hashlib
import re
import shlex
import subprocess
import sys
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime, timedelta
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import httpx
from pydantic import BaseModel

from wade.git.checkout import checkout_locations, primary_checkout, snapshot
from wade.models.activity import Exclusions, Registration
from wade.models.config import ProviderID
from wade.models.continuity import Checkout, TaskKey
from wade.models.recipe import DeliveryConfig
from wade.models.task import Task, TaskDependency, TaskState, parse_dependency_refs
from wade.models.task_creation import Assignees, Assignment, PreviewKey, TaskDraft, TaskPreview
from wade.providers.base import AbstractTaskProvider
from wade.providers.clickup import ClickUpProvider
from wade.providers.github import GitHubProvider
from wade.providers.markdown import MarkdownIssueProvider, MarkdownProviderError
from wade.services import (
    approval,
    associations,
    delivery_preview,
    jobs,
    personal,
    project_setup,
    task_status,
)
from wade.services.continuity import task_key, task_scope
from wade.ui.console import literal
from wade.utils import safe_state
from wade.utils.filelock import file_lock
from wade.utils.http import APIError
from wade.utils.process import CommandError


class Project(BaseModel, frozen=True):
    root: Path
    checkout: Checkout
    config: DeliveryConfig
    rules: Exclusions
    scope: str
    extra: Exclusions | None = None


def settings(path: Path) -> DeliveryConfig:
    root = primary_checkout(path)
    _, common = checkout_locations(root)
    config = project_setup.preferred_settings(root, common)
    if config is None:
        raise ValueError("Run wade init in the primary checkout or commit its project settings.")
    return config


def project(path: Path, *, repo: str | None = None, extra: Exclusions | None = None) -> Project:
    """An explicit read scope follows the same personal connection as Today.

    `extra` holds filters that are not committed yet, for a view that already honors them.
    """
    selected = personal.selection(repo) if repo is not None else None
    root = primary_checkout(selected.root if selected else path)
    checkout = snapshot(root).checkout
    if selected:
        if root != selected.root or checkout.common_dir != selected.common_dir:
            raise ValueError("The registered checkout changed. Run wade repo add again.")
        tracker = personal.tracker(selected)
        if not tracker:
            raise ValueError(f"No tracker configured for {selected.alias}.")
        config = DeliveryConfig(
            version=3, provider=tracker, exclude=personal.project_exclusions(root)
        )
    else:
        config = settings(root)
    rules = personal.delivery_rules(checkout.common_dir, config.exclude)
    if extra:
        rules = personal.combine(extra, rules)
    scope = task_scope(checkout, config.provider)
    if (
        selected
        and config.provider.name == ProviderID.CLICKUP
        and (config.provider.settings.get("list_id") in rules.lists)
    ):
        raise ValueError("The configured ClickUp list is excluded.")
    if config.provider.name == ProviderID.MARKDOWN and not personal.visible_file(
        root, Path(scope), rules
    ):
        raise ValueError("The task file is excluded.")
    return Project(
        root=root, checkout=checkout, config=config, rules=rules, scope=scope, extra=extra
    )


@contextmanager
def provider(source: Project) -> Iterator[AbstractTaskProvider]:
    config = source.config.provider
    if config.name == ProviderID.GITHUB:
        yield GitHubProvider(config, repository=source.scope)
    elif config.name == ProviderID.CLICKUP:
        with closing(ClickUpProvider(config)) as clickup:
            yield clickup
    else:
        yield MarkdownIssueProvider(config, project_root=source.root)


_REQUEST_ERRORS = (
    APIError,
    httpx.HTTPError,
    CommandError,
    TimeoutError,
    subprocess.TimeoutExpired,
    KeyError,
)


@contextmanager
def access(
    path: Path, *, repo: str | None = None, extra: Exclusions | None = None
) -> Iterator[Project]:
    """Keep raw provider payloads out of diagnostics, including after uncertain writes."""
    try:
        yield project(path, repo=repo, extra=extra)
    except MarkdownProviderError as exc:
        raise ValueError(literal(str(exc))) from None
    except _REQUEST_ERRORS as exc:
        raise ValueError(
            "Tracker request failed. Check the destination and any recent changes before retrying."
        ) from exc


def read(source: Project, number: str) -> Task:
    task, key, custom_id, list_id = delivery_preview.resolve_task(
        source.checkout, source.config, number
    )
    if not associations.allowed(key, custom_id, list_id, source.rules):
        raise ValueError("The task or list is excluded.")
    return task


def _list(source: Project) -> str:
    name = source.config.provider.settings.get("list_id")
    if not name or name in source.rules.lists:
        raise ValueError("The configured ClickUp list is missing or excluded.")
    return name


def viewer(source: Project) -> str | None:
    """One signed-in account for the Tasks list, even with several assignees per task."""
    try:
        with provider(source) as client:
            if isinstance(client, (ClickUpProvider, GitHubProvider)):
                return client.viewer()
    except (*_REQUEST_ERRORS, ValueError, OSError):
        pass  # The list and its explicit unassigned rows are still usable.
    return None


def tasks(source: Project, state: str, limit: int, *, hierarchy: bool = False) -> list[Task]:
    if state not in {"all", "open", "closed"}:
        raise ValueError("Use --state open, closed or all.")
    selected = None if state == "all" else TaskState(state)
    with provider(source) as client:
        if isinstance(client, ClickUpProvider):
            _list(source)
            return client.list_tasks(
                state=selected, limit=limit, exclusions=source.rules, include_subtasks=hierarchy
            )
        hidden = source.rules.tasks
        if selected == TaskState.OPEN and isinstance(client, MarkdownIssueProvider):
            # Only a task file keeps work in progress apart. It is still open work.
            rows = client.list_tasks(state=None, limit=sys.maxsize)
            return [t for t in rows if t.state != TaskState.CLOSED and t.id not in hidden][:limit]
        if hierarchy and isinstance(client, GitHubProvider):
            rows = client.list_tasks(state=selected, limit=limit + len(hidden), hierarchy=True)
        else:
            rows = client.list_tasks(state=selected, limit=limit + len(hidden))
        return [t for t in rows if t.id not in hidden][:limit]


def _confirm(source: Project, action: str, args: list[str], *, shown: str = "") -> None:
    """A browser action lists the details beside its question. `shown` then replaces them."""
    if shown and jobs.current():
        action = shown
    question = f"{action} on {source.config.provider.name} {literal(source.scope)}?"
    command = shlex.join(["wade", "task", *args])
    if not approval.can_confirm():
        retry = f" with {command}" if command.replace("\n", "").isprintable() else ""
        raise approval.NeedsTerminalError(
            f"{question}\nReview and confirm in a separate terminal{retry}."
        )
    if not approval.confirm_action(question, command):
        raise jobs.DeclinedError("Cancelled. No tracker changes.")


def _recheck(source: Project) -> None:
    current = project(source.root, extra=source.extra)
    if (
        current.root,
        current.checkout.common_dir,
        current.scope,
        current.config.provider,
        current.rules,
    ) != (
        source.root,
        source.checkout.common_dir,
        source.scope,
        source.config.provider,
        source.rules,
    ):
        raise ValueError("The tracker changed. Review the destination again.")


def one_line(text: str) -> bool:
    """Joined emoji such as a family hold an invisible joiner that is safe to show."""
    return bool(text.strip()) and text.replace("\u200d", "").isprintable()


def _contents(
    source: Project, title: str, body: str, labels: list[str]
) -> tuple[str, str, list[str]]:
    if len(title) > 256 or not one_line(title):
        raise ValueError("Supply a one-line title of up to 256 characters.")
    title = title.strip()
    if not all(one_line(name) for name in labels):
        raise ValueError("Use one nonempty line per label.")
    labels = [name.strip() for name in labels]
    if source.config.provider.name == ProviderID.MARKDOWN:
        if any("," in name for name in labels):
            raise ValueError("Use a separate --label for each Markdown label.")
        body = body.lstrip("\r\n")
    return title, body, labels


def assignment_args(selection: Assignment) -> list[str]:
    if selection.clear:
        return ["--unassigned"]
    args: list[str] = []
    for flag, people in (("--assignee", selection.add), ("--remove-assignee", selection.remove)):
        for person in people:
            args.extend((flag, person))
    return args


def create_args(assignees: Assignees | None) -> list[str]:
    if assignees is None:
        return []
    return assignment_args(Assignment(add=assignees, clear=not assignees))


def _user_id(value: str | None) -> int:
    if not value or not re.fullmatch(r"[1-9][0-9]{0,18}", value):
        raise ValueError("Cannot verify a ClickUp user ID. Use me or a positive numeric user ID.")
    return int(value)


def _resolve_users(people: Assignees, me: str | None) -> tuple[int, ...]:
    return tuple(dict.fromkeys(_user_id(me if person == "me" else person) for person in people))


def _create_users(source: Project, people: Assignees | None) -> tuple[int, ...] | None:
    if source.config.provider.name == ProviderID.CLICKUP:
        requested = ("me",) if people is None else people
        return _resolve_users(requested, viewer(source) if "me" in requested else None)
    if people is not None:
        raise ValueError("Task assignment is only available for ClickUp.")
    return None


def _members(task: Task) -> set[int]:
    if task.assignees is None or None in task.assignees:
        raise ValueError("Cannot verify all ClickUp assignees. Check for a group or missing user.")
    return {_user_id(person) for person in task.assignees}


def user_list(people: Iterable[int]) -> str:
    return ", ".join(map(str, people)) or "Unassigned"


def create(
    source: Project,
    title: str,
    body: str,
    labels: list[str],
    *,
    body_file: str | None = None,
    assignees: Assignees | None = None,
) -> Task:
    title, body, labels = _contents(source, title, body, labels)
    details = f"Create {literal(title)}"
    args = ["create", "--title", title]
    if source.config.provider.name == ProviderID.CLICKUP:
        details += f" in list {literal(_list(source))}"
    people = _create_users(source, assignees)
    if people is not None:
        details += "\nAssignees · " + user_list(people)
        args.extend(create_args(assignees))
    shown = details
    if labels:
        details += "\nLabels · " + literal(", ".join(labels))
        for label in labels:
            args.extend(("--label", label))
    if body or body_file:
        details += "\n" + literal(body)
        args.extend(("--body-file", body_file) if body_file else ("--body", body))
    _confirm(source, details, args, shown=shown)
    if people is not None and _create_users(source, assignees) != people:
        raise ValueError("The ClickUp account changed. Review the assignees again.")
    return _publish(source, title, body, labels, people)


def _publish(
    source: Project, title: str, body: str, labels: list[str], people: tuple[int, ...] | None
) -> Task:
    _recheck(source)
    with provider(source) as client:
        if people is not None:
            assert isinstance(client, ClickUpProvider)
            created = client.create_task(title, body, labels, assignee_ids=people)
        else:
            created = client.create_task(title, body, labels)
    settings = source.config.provider
    key = task_key(source.checkout, settings, created.id)
    jobs.created(key, settings.settings.get("list_id"))
    retry = f"Check the new task {literal(created.id)} before retrying."
    try:
        result, _, custom_id, home = delivery_preview.resolve_task(
            source.checkout, source.config, created.id, extra=source.extra
        )
        jobs.created(key, home, custom_id)
        members_match = people is None or _members(result) == set(people)
    except (MarkdownProviderError, *project_setup.SETUP_ERRORS, *_REQUEST_ERRORS) as exc:
        raise ValueError(f"{retry} Its details could not be verified.") from exc
    if (
        result.id != created.id
        or not members_match
        or result.title != title
        or result.body.rstrip() != body.rstrip()
        or not set(labels).issubset(label.name for label in result.labels)
        or result.state != TaskState.OPEN
        or (source.config.provider.name == ProviderID.CLICKUP and home != _list(source))
    ):
        raise ValueError(f"{retry} Its details differ.")
    return result


_DRAFTS = (*personal.PERSONAL, "task-drafts")


def _chat_project(repo: str) -> Registration:
    selected = personal.selection(repo)
    if not selected.chat_tasks:
        raise ValueError(
            "In-tool task creation is off. To enable it, review "
            "wade repo add . --chat-tasks in the project checkout."
        )
    return selected


def _proposal(
    selected: Registration,
    source: Project,
    title: str,
    body: str,
    labels: list[str],
    expires: datetime,
    assignees: Assignees | None,
) -> tuple[PreviewKey, TaskPreview]:
    if (source.root, source.checkout.common_dir) != (selected.root, selected.common_dir):
        raise ValueError("The registered checkout changed. Run wade repo add again.")
    title, body, labels = _contents(source, title, body, labels)
    name = source.config.provider.name
    preview = TaskPreview(
        project=selected.alias,
        provider=name,
        destination=source.scope,
        list_id=_list(source) if name == ProviderID.CLICKUP else None,
        draft=TaskDraft(title=title, body=body, labels=tuple(labels), assignees=assignees),
        assignee_ids=_create_users(source, assignees),
        expires=expires,
    )
    records = (selected, source.config.provider, source.rules, preview)
    key = hashlib.sha256(b"\n".join(row.model_dump_json().encode() for row in records)).hexdigest()
    return PreviewKey(id=key, expires=expires), preview


def _filename(selected: Registration) -> str:
    # One outstanding draft per project. Editing the proposal retires its earlier ID.
    return hashlib.sha256(selected.alias.encode()).hexdigest() + ".json"


def preview_task(
    repo: str, title: str, body: str, labels: list[str], *, assignees: Assignees | None = None
) -> tuple[str, TaskPreview]:
    """Store a digest and expiry only. The assistant still has the original arguments."""
    selected = _chat_project(repo)
    with access(selected.root, extra=personal.exclusions(selected)) as source:
        key, proposal = _proposal(
            selected, source, title, body, labels, datetime.now(UTC) + timedelta(hours=1), assignees
        )
    home = Path.home()
    with safe_state.hold_state_file(home, _DRAFTS, "lock"):
        if not safe_state.atomic_write_state_file(
            home, _DRAFTS, _filename(selected), key.model_dump_json().encode()
        ):
            raise ValueError("Cannot save the task preview ID. Check ~/.wade/personal.")
    return key.id, proposal


def apply_task(
    repo: str,
    identifier: str,
    title: str,
    body: str,
    labels: list[str],
    *,
    assignees: Assignees | None = None,
) -> Task:
    """The host collects a yes. WADE binds it to one exact, single-use create operation."""
    selected = _chat_project(repo)
    home, name = Path.home(), _filename(selected)
    with access(selected.root, extra=personal.exclusions(selected)) as source:
        with safe_state.hold_state_file(home, _DRAFTS, "lock"):
            data = safe_state.read_state_file(home, _DRAFTS, name)
            stored = PreviewKey.model_validate_json(data) if data else None
            if not stored or stored.id != identifier:
                raise ValueError("Task preview changed or already used. Check the tracker first.")
            if stored.expires <= datetime.now(UTC):
                raise ValueError("Task preview expired. Preview it again.")
            key, proposal = _proposal(
                selected, source, title, body, labels, stored.expires, assignees
            )
            if key != stored:
                raise ValueError("The task or tracker changed. Preview edits again.")
            # Consume before writing to the tracker. A lost response must not create two tasks.
            if not safe_state.delete_state_file(home, _DRAFTS, name):
                raise ValueError("Cannot consume this preview. No task created.")
        draft = proposal.draft
        return _publish(source, draft.title, draft.body, list(draft.labels), proposal.assignee_ids)


def _update_assignees(
    source: Project,
    client: ClickUpProvider,
    key: TaskKey,
    custom: str | None,
    home: str | None,
    body: str | None,
    before: set[int],
    after: set[int],
) -> None:
    # A lost reply can still mean success. Verify once before any comment.
    with suppress(*_REQUEST_ERRORS, OSError):
        client.edit_task(
            key.task_id,
            body=body,
            add=tuple(sorted(after - before)),
            remove=tuple(sorted(before - after)),
        )
    retry = "The ClickUp update could not be verified. Read the task before retrying."
    try:
        changed, actual, alias, location = delivery_preview.resolve_task(
            source.checkout, source.config, key.task_id, extra=source.extra
        )
        members = _members(changed)
    except (*project_setup.SETUP_ERRORS, *_REQUEST_ERRORS) as exc:
        raise ValueError(retry) from exc
    if (
        (actual, alias, location) != (key, custom, home)
        or members != after
        or (body is not None and changed.body.rstrip() != body.rstrip())
    ):
        raise ValueError(retry)


def update(
    source: Project,
    number: str,
    file: Path | None,
    comment: str | None,
    *,
    assignment: Assignment | None = None,
    expected: tuple[TaskKey, str | None, str | None] | None = None,
) -> None:
    assignment = assignment or Assignment()
    assigning = bool(assignment.add or assignment.remove or assignment.clear)
    if assigning and source.config.provider.name != ProviderID.CLICKUP:
        raise ValueError("Task assignment is only available for ClickUp.")
    before, key, custom, home = delivery_preview.resolve_task(
        source.checkout, source.config, number, extra=source.extra
    )
    if expected and (expected != (key, custom, home) or before.state == TaskState.CLOSED):
        raise ValueError("The task changed. Refresh it before updating.")
    args = ["update"]
    action = f"Update {literal(key.task_id)} · {literal(before.title)}"
    body = None
    if file is not None:
        body = file.read_text(encoding="utf-8")
        if not body.strip():
            raise ValueError("The replacement body is empty.")
        action += f"\nReplace the whole body with {literal(body)}"
        if source.config.provider.name != ProviderID.MARKDOWN:
            action += (
                "\nA simultaneous remote edit could be overwritten. Use --comment to add a note."
            )
        args.extend(("--plan-file", str(file)))
    if comment:
        action += f"\nPost a comment saying {literal(comment)}"
        args.extend(("--comment", comment))
    if assigning:
        members = _members(before)
        me = viewer(source) if "me" in (*assignment.add, *assignment.remove) else None
        add = set(_resolve_users(assignment.add, me))
        remove = set(_resolve_users(assignment.remove, me))
        if add & remove:
            raise ValueError("Cannot add and remove the same ClickUp assignee.")
        after = set() if assignment.clear else (members | add) - remove
        action += f"\nAssignees · {user_list(sorted(members))} → {user_list(sorted(after))}"
        args.extend(assignment_args(assignment))
    elif body is None and not comment:
        raise ValueError(
            "Supply --plan-file, --comment, --assignee, --remove-assignee, "
            "--unassigned or a suggested --status."
        )
    args.extend(("--", number))
    _confirm(source, action, args)
    with file_lock(task_status.lock_path(key), create_parent=False), provider(source) as client:
        _recheck(source)
        current, identity, _, current_home = delivery_preview.resolve_task(
            source.checkout, source.config, number, extra=source.extra
        )
        if (current, identity, current_home) != (before, key, home):
            raise ValueError("The task changed. Review it again before updating.")
        if isinstance(client, MarkdownIssueProvider):
            client.update_task(key.task_id, body=body, comment=comment, expected=before)
            return
        if assigning:
            assert isinstance(client, ClickUpProvider)
            if me is not None and client.viewer() != me:
                raise ValueError("The ClickUp account changed. Review the assignees again.")
            _update_assignees(source, client, key, custom, home, body, members, after)
        elif body is not None:
            changed = client.update_task(key.task_id, body=body)
            if changed.id != key.task_id or changed.body.rstrip() != body.rstrip():
                raise ValueError(
                    "The body update could not be verified. Read the task before retrying."
                )
        if comment:
            try:
                client.comment_on_task(key.task_id, comment)
            except (OSError, *_REQUEST_ERRORS) as exc:
                if body is None and not assigning:
                    raise
                updated = "task" if assigning else "body"
                raise ValueError(
                    f"The {updated} was updated. Check for the comment before retrying."
                ) from exc


def dependencies(source: Project, numbers: list[str]) -> list[TaskDependency]:
    """Read only declared links. No implicit agent, edits or tracker writes."""
    if not numbers:
        raise ValueError("Supply the task IDs to check.")
    selected: dict[str, Task] = {}
    aliases: dict[str, str] = {}
    for number in numbers:
        task, _, custom_id, _ = delivery_preview.resolve_task(
            source.checkout, source.config, number
        )
        selected[task.id] = task
        for name in (task.id, custom_id):
            if name and aliases.setdefault(name, task.id) != task.id:
                raise ValueError(f"Ambiguous task reference {literal(name)}.")
    edges: set[tuple[str, str]] = set()
    for task in selected.values():
        refs = parse_dependency_refs(task.body, source.config.provider.name)
        edges.update((task.id, aliases.get(ref, ref)) for ref in refs["depends_on"])
        edges.update((aliases.get(ref, ref), task.id) for ref in refs["blocks"])
    graph: TopologicalSorter[str] = TopologicalSorter()
    for task_id, dependency in sorted(edges):
        for name in (task_id, dependency):
            if name not in selected:
                raise ValueError(f"Include referenced task {literal(name)} in the check.")
        graph.add(task_id, dependency)
    try:
        graph.prepare()
    except CycleError as exc:
        raise ValueError("Dependency cycle involving " + literal(", ".join(exc.args[1]))) from None
    return [TaskDependency(task=task, depends_on=other) for task, other in sorted(edges)]
