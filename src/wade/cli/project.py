"""Group registered repositories into projects. A project only narrows what a view shows."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated

import typer

from wade.cli.activity import personal_errors
from wade.cli.board import board_app
from wade.models.activity import Registration
from wade.models.repo_groups import COLORS, Color, Group
from wade.services import personal, repo_groups
from wade.ui.console import literal

project_app = typer.Typer(
    help="Group repositories into projects, to see only their work.", no_args_is_help=True
)
Name = Annotated[str, typer.Argument(metavar="PROJECT", help="Name of the project.")]
Aliases = Annotated[
    list[str], typer.Argument(metavar="REPO...", help="Registered aliases or . for this repo.")
]
_COLORS = ", ".join(COLORS)


def _members(aliases: Iterable[str]) -> list[Registration]:
    state = personal.registry()
    return [personal.selection(alias, state) for alias in aliases]


def _show(group: Group) -> None:
    names = [p.alias for p in repo_groups.members(group, personal.registry().projects)]
    typer.echo(literal(f"{group.name} · {', '.join(names) or 'no repositories yet'}"))


@project_app.command("list")
def list_projects(as_json: bool = typer.Option(False, "--json")) -> None:
    """Show each project with its repositories, and those without one."""
    with personal_errors():
        found = repo_groups.listed()
        if as_json:
            typer.echo(found.model_dump_json())
            return
        for group in found.projects:
            names = ", ".join(group.repositories) or "no repositories yet"
            typer.echo(literal(f"{group.name} · {names}"))
        if not found.projects:
            typer.echo("No projects. Run wade project create NAME REPO...")
        if found.ungrouped:
            typer.echo(literal("No project · " + ", ".join(found.ungrouped)))


@project_app.command("create")
def create(
    name: Name,
    repos: Annotated[
        list[str] | None,
        typer.Argument(metavar="[REPO...]", help="Registered aliases or . for this repo."),
    ] = None,
    color: Annotated[Color | None, typer.Option("--color", help=f"One of {_COLORS}.")] = None,
) -> None:
    """Name a group of repositories. One repository can be in several."""
    with personal_errors():
        _show(repo_groups.create(name, _members(repos or ()), color))


@project_app.command("add")
def add(name: Name, repos: Aliases) -> None:
    """Put registered repositories in a project."""
    with personal_errors():
        _show(repo_groups.add(name, _members(repos)))


@project_app.command("remove")
def remove(name: Name, repos: Aliases) -> None:
    """Take repositories out of a project. They stay registered."""
    with personal_errors():
        _show(repo_groups.remove(name, _members(repos)))


@project_app.command("rename")
def rename(name: Name, new: str = typer.Argument(..., metavar="NEW_NAME")) -> None:
    """Give a project another name."""
    with personal_errors():
        _show(repo_groups.rename(name, new))


@project_app.command("color")
def color(name: Name, value: Annotated[Color, typer.Argument(metavar="COLOR")]) -> None:
    """Change how a project looks in wade ui."""
    with personal_errors():
        group = repo_groups.recolor(name, value)
        typer.echo(literal(f"{group.name} · {group.color}"))


@project_app.command("delete")
def delete(name: Name) -> None:
    """Forget a project. Its repositories stay registered."""
    with personal_errors():
        group = repo_groups.delete(name)
        typer.echo(literal(f"Deleted {group.name}. Its repositories stay registered."))


# `wade board` had this name before. No subcommand is in both.
for command in board_app.registered_commands:
    assert command.callback
    project_app.command(command.name, hidden=True)(command.callback)
