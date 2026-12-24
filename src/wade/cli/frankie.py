"""Start a conversation, or read the same briefing from an existing assistant."""

from __future__ import annotations

import json
from typing import Annotated

import typer
from crossby.models.ai import AIToolID, EffortLevel

from wade.cli.activity import personal_errors
from wade.cli.daily import Offline, Repo
from wade.services import frankie, usage_alerts
from wade.ui.console import literal

Tool = Annotated[AIToolID | None, typer.Option("--tool", help="Interactive AI tool.")]
Model = Annotated[str | None, typer.Option("--model", help="Model ID for the selected tool.")]
Effort = Annotated[EffortLevel | None, typer.Option("--effort", help="Reasoning effort.")]


def config_frankie(
    tool: Tool = None,
    model: Model = None,
    effort: Effort = None,
    as_json: bool = typer.Option(False, "--json", help="Inspect personal preferences."),
) -> None:
    """Show or replace your personal Frankie default. Only --tool is required to save."""
    with personal_errors():
        if tool is not None:
            if as_json:
                raise typer.BadParameter("Use --json alone to inspect Frankie settings.")
            if frankie.configure(frankie.select(tool, model, effort)):
                typer.echo("Saved your personal Frankie default.")
            else:
                typer.echo("Cancelled. Frankie settings unchanged.")
            return
        if model is not None or effort is not None:
            raise typer.BadParameter("Supply --tool with --model or --effort.")
        view = frankie.settings()
        if as_json:
            typer.echo(view.model_dump_json())
            return
        selected = frankie.describe(view.default) if view.default else "choose on first launch"
        typer.echo(literal(f"Frankie · {selected}"))
        typer.echo("Available tools · " + (", ".join(view.tools) or "none"))


def config_usage_alerts(
    at: int | None = typer.Option(
        None, "--at", min=1, max=100, help="Percent of a limit that is used up."
    ),
    off: bool = typer.Option(False, "--off", help="Stop the alerts."),
    as_json: bool = typer.Option(False, "--json", help="Inspect the current choice."),
) -> None:
    """Choose when Frankie tells you that an AI account nears its limit."""
    with personal_errors():
        if sum((at is not None, off, as_json)) > 1:
            raise typer.BadParameter("Use one of --at, --off or --json.")
        if at is not None or off:
            usage_alerts.choose(at)
        percent = usage_alerts.level()
        if as_json:
            typer.echo(json.dumps({"percent": percent}))
        elif percent is None:
            typer.echo("Usage alerts are off. Turn them on with wade config usage-alerts --at 80.")
        else:
            typer.echo(f"Frankie tells you at {percent}% of a limit, while wade ui is open.")


def frankie_cmd(
    question: str | None = typer.Argument(None, help="Opening question for the assistant."),
    repo: Repo = None,
    tool: Tool = None,
    model: Model = None,
    effort: Effort = None,
    as_json: bool = typer.Option(False, "--json", help="Read the shortlist without starting AI."),
    offline: Offline = False,
) -> None:
    """Discuss priorities across registered projects. Tool overrides last one session."""
    with personal_errors():
        if as_json:
            if any(value is not None for value in (tool, model, effort, question)):
                raise typer.BadParameter("Use --json with only --repo or --offline.")
            typer.echo(frankie.briefing(repo, offline=offline).model_dump_json(exclude_none=True))
            return
        if offline:
            raise typer.BadParameter("Use --offline with --json to read without launching AI.")
        alias = frankie.launch_scope(repo)
        view = frankie.settings() if tool is None else None
        if view and not view.default:
            if not view.tools:
                raise typer.BadParameter("Install an interactive AI tool first.")
            typer.echo("Available tools · " + ", ".join(view.tools))
            tool = typer.prompt("Frankie tool", default=next(iter(view.tools)).value, type=AIToolID)
            frankie.adapter_for(frankie.select(tool, model, effort))
            typer.echo("Choose No to use this tool just once. Ctrl+C cancels the launch.")
            frankie.configure(frankie.select(tool, None, None))
        choice = frankie.select(tool, model, effort, view.default if view else None)
        typer.echo(
            literal(f"Frankie · {frankie.describe(choice)} · {alias or 'all registered projects'}")
        )
        raise typer.Exit(frankie.launch(choice, alias, question))
