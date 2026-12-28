"""Answer what a page asks to read: formatted text, changed lines, failed checks, editors."""

from __future__ import annotations

from pydantic import BaseModel, ValidationError

from wade.config.loader import ConfigError
from wade.models.cockpit import Overview
from wade.models.reading import READ, ReadChecks, ReadEditors, ReadFile, ReadText
from wade.models.repo_groups import Scope
from wade.services import cockpit, editors, repo_groups, rich_text


def respond(view: Overview | None, body: bytes) -> BaseModel:
    try:
        request = READ.validate_json(body)
    except ValidationError:
        raise ConfigError("Refresh this page and try again.") from None
    if isinstance(request, ReadText):
        return rich_text.read(request.text)
    if isinstance(request, ReadEditors):
        return editors.installed()
    if view is None:
        raise ConfigError("Refresh this work first.")
    if isinstance(request, ReadFile):
        return cockpit.patch(view, request)
    if isinstance(request, ReadChecks):
        mark = view.marks.get(request.project)
        if not mark or (request.mark is not None and request.mark != mark):
            raise ConfigError("Repository changed. Refresh and try again.")
        target = f"{request.project}@repo.{mark}"
        repo_groups.covered(target)
        scope = Scope(repo=request.project)
        if request.group and "." in request.group:
            scope = Scope(project=request.group)
        elif request.registered and request.registered == view.registered:
            scope = Scope()
        repo_groups.covered(scope)
        checked = cockpit.failed_checks(view, request)
        repo_groups.covered(target)
        repos = repo_groups.covered(scope)
        marks = {
            repo.alias: observed
            for repo in repos
            if (observed := repo_groups.mark([repo])) == view.marks.get(repo.alias)
        }
        if (
            scope.repo is None
            and scope.project is None
            and repo_groups.mark(repos) != view.registered
        ):
            marks = {}
        return checked.model_copy(
            update={
                "project": request.project,
                "number": request.number,
                "marks": marks if mark == marks.get(request.project) else {},
            }
        )
    return cockpit.open_folder(view, request)
