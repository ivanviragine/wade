"""The projects of the page, from the same file as `wade project`."""

from __future__ import annotations

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.models.cockpit import Overview
from wade.models.cockpit_launch import Ready
from wade.models.cockpit_projects import (
    REQUEST,
    AddRepositories,
    DeleteProject,
    Discovery,
    FindRepositories,
    LookAt,
    ProjectPanel,
    SaveProject,
)
from wade.services import new_repositories, personal, repo_groups


def panel(repo: str | None) -> ProjectPanel | None:
    """A page that was opened for one repository has nothing to choose."""
    if repo:
        return None
    try:
        found = repo_groups.listed()
    except personal.PersonalError as exc:
        return ProjectPanel(problem=str(exc))
    return ProjectPanel(**dict(found))


def fits(view: Overview, projects: ProjectPanel | None) -> bool:
    """Whether both name the same repositories. An alias can move while GitHub is answering."""
    if projects and not projects.problem:
        return projects.registered == view.registered
    return repo_groups.mark(personal.registry().projects) == view.registered


def respond(repo: str | None, body: bytes) -> ProjectPanel | Discovery | Ready:
    try:
        request = REQUEST.validate_json(body)
    except ValidationError:
        raise ConfigError("Check the name and the repositories of this project.") from None
    saved = None
    if repo:
        raise ConfigError("Open wade ui without --repo to use projects.")
    if isinstance(request, FindRepositories):
        return new_repositories.find()
    if isinstance(request, LookAt):
        return new_repositories.look(request.path)
    if isinstance(request, AddRepositories):
        return new_repositories.ready(request)
    if isinstance(request, DeleteProject):
        repo_groups.delete(request.id)
    elif isinstance(request, SaveProject):
        with personal.registry_lock():
            state = personal.registry()
            if (request.add or request.remove or request.registered is not None) and (
                request.registered != repo_groups.mark(state.projects)
            ):
                raise ConfigError(
                    "Your repositories have changed. Refresh and check the list first."
                )
            saved = repo_groups.save(
                request.id,
                name=request.name,
                color=request.color,
                added=[personal.by_alias(alias, state) for alias in request.add],
                removed=[personal.by_alias(alias, state) for alias in request.remove],
            ).id
    shown = panel(repo)
    assert shown
    return shown.model_copy(update={"saved": saved})
