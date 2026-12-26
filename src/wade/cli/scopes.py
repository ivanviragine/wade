"""One spelling of what a personal view covers."""

from __future__ import annotations

from typing import Annotated

import typer

from wade.models.repo_groups import Scope

Repo = Annotated[
    str | None, typer.Option("--repo", help="One registered alias or . for this repo.")
]
Project = Annotated[
    str | None, typer.Option("--project", help="One of your projects. See wade project list.")
]


def chosen(repo: str | None, project: str | None) -> Scope | None:
    if repo is None and project is None:
        return None
    if repo is not None and project is not None:
        raise typer.BadParameter("Use --repo or --project, not both.")
    return Scope(repo=repo, project=project)
