"""Optional project status on an existing GitHub issue card."""

from __future__ import annotations

import time
from pathlib import Path

from wade.git.checkout import origin_repository
from wade.models.config import ProviderID
from wade.models.daily import TaskFact
from wade.models.preferences import Directory, DirectoryItem
from wade.models.project import (
    ProjectDescriptor,
    ProjectError,
    ProjectField,
    StatusBoard,
)
from wade.providers.github_projects import GitHubProjectsProvider


def _client(
    root: Path, board: StatusBoard, repository: str, deadline: float
) -> GitHubProjectsProvider:
    host = repository.partition("/")[0]
    if origin_repository(root) != repository or board.hostname not in (None, host):
        raise ValueError("Use a status project on this issue repository's GitHub host.")
    return GitHubProjectsProvider(root, host, deadline=deadline)


def _field(
    client: GitHubProjectsProvider, board: StatusBoard
) -> tuple[ProjectDescriptor, ProjectField]:
    schema = client.schema(board)
    fields = [field for field in schema.fields if field.name == board.field]
    if (
        len(fields) != 1
        or fields[0].type != "SINGLE_SELECT"
        or fields[0].is_issue_field is not False
    ):
        raise ValueError("Choose one project-owned single-select field by its exact name.")
    field = fields[0]
    if len({o.name.casefold() for o in field.options}) != len(field.options):
        raise ValueError("Several board choices share a name. Rename them before connecting.")
    return schema.project, field


def discover(root: Path, board: StatusBoard) -> Directory:
    """Resolve selectable names on this origin's host without reading any issues."""
    repository = origin_repository(root)
    if not repository:
        raise ValueError("Select a project with a GitHub origin.")
    try:
        client = _client(root, board, repository, time.monotonic() + 10)
        _, field = _field(client, board)
    except (ProjectError, KeyError, TypeError) as exc:
        raise ValueError(
            "Cannot read the project. Check its owner, number and GitHub access."
        ) from exc
    return Directory(
        kind="statuses",
        items=tuple(DirectoryItem(id=o.id, name=o.name, type="option") for o in field.options),
    )


def attach(
    root: Path, board: StatusBoard, tasks: tuple[TaskFact, ...], deadline: float
) -> tuple[TaskFact, ...]:
    """Only enrich live observations. The underlying issue remains open or closed."""
    issues = [t.key for t in tasks if t.key.provider == ProviderID.GITHUB and not t.closed]
    if not issues:
        return tasks
    repo = issues[0].scope
    if any(key.scope != repo for key in issues):
        raise ValueError("Choose issues from the registered repository.")
    client = _client(root, board, repo, deadline)
    try:
        project, field = _field(client, board)
        positions = client.positions(repo, tuple(t.task_id for t in issues), project, field)
    except (ProjectError, KeyError, TypeError) as exc:
        raise ValueError(
            "Cannot verify GitHub project status. Check the board and access."
        ) from exc
    result = []
    for task in tasks:
        card = positions.get(task.key.task_id) if task.key in issues else None
        if card:
            name = next((o.name for o in card.options if o.id == card.option_id), None)
            task = task.model_copy(update={"board": card, "board_status": name})
        result.append(task)
    return tuple(result)


def update(root: Path, board: StatusBoard, task: TaskFact, status: str) -> None:
    card = task.board
    if not card or not card.writable or not (option := card.option(status)):
        raise ValueError("Choose an existing, writable project card and status.")
    client = _client(root, board, task.key.scope, time.monotonic() + 10)
    try:
        client.update_status(card, option.id)
    except ProjectError as exc:
        # The normal status path always reads the card back, including an uncertain write.
        raise ValueError("The project update was not acknowledged.") from exc


def verified(original: TaskFact, observed: TaskFact, status: str) -> bool:
    """An identically named choice on another card or field is not confirmation."""
    before = original.board
    if not before or not (option := before.option(status)):
        return False
    return observed.board == before.model_copy(update={"option_id": option.id})
