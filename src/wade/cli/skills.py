"""Inspect the methods available to recipes."""

from pathlib import Path

import typer

from wade.services import project_views
from wade.services.project_setup import SETUP_ERRORS
from wade.ui.console import literal

skills_app = typer.Typer(help="Inspect the project's recipe methods.", no_args_is_help=True)


def _show(*, check: bool, base: str | None = None) -> None:
    try:
        for line in project_views.methods(Path.cwd(), check=check, base=base):
            typer.echo(literal(line))
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None


@skills_app.command("list")
def list_skills() -> None:
    """Show the primary checkout's confirmed role bindings."""
    _show(check=False)


@skills_app.command("check")
def check_skills(base: str | None = typer.Option(None, "--base")) -> None:
    """Verify the configured methods against the selected delivery branch."""
    _show(check=True, base=base)
