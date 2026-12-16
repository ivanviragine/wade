"""Navigate checkouts using exact selectors and the delivery cleanup checks."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from wade.cli.activity import personal_errors
from wade.services import project_views
from wade.ui.console import literal

worktree_app = typer.Typer(help="Find and clean up local checkouts.", no_args_is_help=True)


@worktree_app.command("list")
def list_worktrees(as_json: bool = typer.Option(False, "--json")) -> None:
    """List Git worktrees, including ones created outside WADE."""
    with personal_errors():
        rows = project_views.entries(Path.cwd())
    if as_json:
        typer.echo(json.dumps([row.model_dump(mode="json") for row in rows]))
        return
    if any(row.history_unavailable for row in rows):
        typer.echo("Cannot read delivery history. Showing Git checkouts only.", err=True)
    for row in rows:
        parts = [row.branch or "(bare)", (row.head or "")[:10], row.path]
        if row.task:
            parts.extend([row.custom_id or row.task, row.phase or ""])
        if row.pr:
            parts.append(f"PR #{row.pr}")
        typer.echo(literal(" · ".join(parts)))


@worktree_app.command()
def cd(target: str = typer.Argument(..., help="Exact branch, checkout path or task ID.")) -> None:
    """Print the path, or change directory with the shell-init wrapper installed."""
    with personal_errors():
        typer.echo(project_views.select(Path.cwd(), target).path)


@worktree_app.command()
def remove(
    target: str = typer.Argument(..., help="Exact branch, checkout path or task ID."),
) -> None:
    """Confirm removal of a clean, verified merged delivery and its local branch."""
    with personal_errors():
        typer.echo(literal(project_views.remove(Path.cwd(), target)))
