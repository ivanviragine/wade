"""Start a conversation, or read the same briefing from an existing assistant."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from crossby.models.ai import AIToolID, EffortLevel

from wade.cli.activity import personal_errors
from wade.cli.daily import Offline
from wade.cli.scopes import Project, Repo, chosen
from wade.services import ask, usage_alerts
from wade.ui.console import literal

Tool = Annotated[AIToolID | None, typer.Option("--tool", help="Interactive AI tool.")]
Model = Annotated[str | None, typer.Option("--model", help="Model ID for the selected tool.")]
Effort = Annotated[EffortLevel | None, typer.Option("--effort", help="Reasoning effort.")]


def config_ask(
    tool: Tool = None,
    model: Model = None,
    effort: Effort = None,
    as_json: bool = typer.Option(False, "--json", help="Inspect personal preferences."),
) -> None:
    """Show or replace the assistant that answers for WADE. Only --tool is required to save."""
    with personal_errors():
        if tool is not None:
            if as_json:
                raise typer.BadParameter("Use --json alone to inspect your default assistant.")
            if ask.configure(ask.select(tool, model, effort)):
                typer.echo("Saved your default assistant.")
            else:
                typer.echo("Cancelled. Your default assistant is unchanged.")
            return
        if model is not None or effort is not None:
            raise typer.BadParameter("Supply --tool with --model or --effort.")
        view = ask.settings()
        if as_json:
            typer.echo(view.model_dump_json())
            return
        selected = ask.describe(view.default) if view.default else "choose on first launch"
        typer.echo(literal(f"Default assistant · {selected}"))
        typer.echo("Available tools · " + (", ".join(view.tools) or "none"))


def config_usage_alerts(
    at: int | None = typer.Option(
        None, "--at", min=1, max=100, help="Percent of a limit that is used up."
    ),
    off: bool = typer.Option(False, "--off", help="Stop the alerts."),
    as_json: bool = typer.Option(False, "--json", help="Inspect the current choice."),
) -> None:
    """Choose when WADE tells you that an AI account nears its limit."""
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
            typer.echo(f"WADE tells you at {percent}% of a limit, while wade ui is open.")


def ask_cmd(
    question: str | None = typer.Argument(None, help="Opening question for the assistant."),
    repo: Repo = None,
    project: Project = None,
    tool: Tool = None,
    model: Model = None,
    effort: Effort = None,
    as_json: bool = typer.Option(False, "--json", help="Read the shortlist without starting AI."),
    offline: Offline = False,
    registered: str | None = typer.Option(None, "--registered", hidden=True),
    worktree: Annotated[Path | None, typer.Option("--worktree", help="Open this checkout.")] = None,
    wide: bool = typer.Option(False, "--all", help="Open all registered repositories."),
    context: str | None = typer.Option(None, "--context", hidden=True),
    page: bool = typer.Option(False, "--page", help="Read this session's current page."),
) -> None:
    """Discuss priorities across registered repositories. Tool overrides last one session."""
    scope = chosen(repo, project)
    with personal_errors():
        if page:
            typer.echo(ask.current_page())
            return
        if wide and (worktree or scope):
            raise typer.BadParameter("Choose --all or a specific checkout.")
        ask.verify_registry(registered)
        if as_json:
            if any(value is not None for value in (tool, model, effort, question, worktree)):
                raise typer.BadParameter("Use --json with only --repo, --project or --offline.")
            selected = ask.briefing(scope, offline=offline, registered=registered)
            typer.echo(selected.model_dump_json(exclude_none=True))
            return
        if offline:
            raise typer.BadParameter("Use --offline with --json to read without launching AI.")
        scope, root = ask.launch_scope(scope, checkout=worktree, wide=wide or bool(registered))
        view = ask.settings() if tool is None else None
        if view and not view.default:
            if not view.tools:
                raise typer.BadParameter("Install an interactive AI tool first.")
            typer.echo("Available tools · " + ", ".join(view.tools))
            tool = typer.prompt("Assistant", default=next(iter(view.tools)).value, type=AIToolID)
            ask.adapter_for(ask.select(tool, model, effort))
            typer.echo("Choose No to use this tool just once. Ctrl+C cancels the launch.")
            ask.configure(ask.select(tool, None, None))
        choice = ask.select(tool, model, effort, view.default if view else None)
        pointers = json.loads(context) if context is not None else None
        target = ask.folder(scope, root)
        typer.echo(literal(f"WADE · via {ask.describe(choice)} · {target}"))
        raise typer.Exit(
            ask.converse(
                choice, scope, question, registered=registered, checkout=root, pointers=pointers
            )
        )
