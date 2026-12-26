"""See and stop browser actions, including after the page and server are closed."""

from __future__ import annotations

import typer

from wade.cli.activity import personal_errors
from wade.cli.scopes import Project, Repo, chosen
from wade.models.cockpit import JobCommand
from wade.services import job_views
from wade.ui.console import literal

jobs_app = typer.Typer(help="List or stop actions started from wade ui.")


@jobs_app.callback(invoke_without_command=True)
def jobs_cmd(ctx: typer.Context, repo: Repo = None, project: Project = None) -> None:
    """List running actions."""
    if ctx.invoked_subcommand:
        if repo is not None or project is not None:
            # Dropping it here would let the command reach work outside this scope.
            raise typer.BadParameter(f"Put this option after {ctx.invoked_subcommand}.")
        return
    with personal_errors():
        running = [view for view in job_views.recent(chosen(repo, project)).jobs if view.live]
        for view in running:
            state = view.phase or view.state
            if view.question:
                state = "waiting for you · " + view.question.text
            typer.echo(
                literal(f"{view.id[:8]} · {view.project} · {view.label} · {view.subject} · {state}")
            )
        if not running:
            typer.echo("No browser actions are running.")


@jobs_app.command("stop")
def stop_cmd(
    job_id: str = typer.Argument(help="ID from wade jobs."),
    repo: Repo = None,
    project: Project = None,
) -> None:
    """Stop one action and its tool. Saved work stays in place."""
    with personal_errors():
        scope = chosen(repo, project)
        job = job_views.find(scope, job_id, stopping=True)
        typer.echo(job_views.command(scope, JobCommand(job=job.id, action="stop")).message)
