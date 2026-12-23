"""Start a conversation, or read the same briefing from an existing assistant."""

from __future__ import annotations

from typing import Annotated

import typer
from crossby.models.ai import AIToolID, EffortLevel

from wade.cli.activity import personal_errors
from wade.cli.daily import Offline, Repo
from wade.services import oracle
from wade.ui.console import literal

Tool = Annotated[AIToolID | None, typer.Option("--tool", help="Interactive AI tool.")]
Model = Annotated[str | None, typer.Option("--model", help="Model ID for the selected tool.")]
Effort = Annotated[EffortLevel | None, typer.Option("--effort", help="Reasoning effort.")]


def config_oracle(
    tool: Tool = None,
    model: Model = None,
    effort: Effort = None,
    as_json: bool = typer.Option(False, "--json", help="Inspect personal preferences."),
) -> None:
    """Show or replace your personal Oracle default. Only --tool is required to save."""
    with personal_errors():
        if tool is not None:
            if as_json:
                raise typer.BadParameter("Use --json alone to inspect Oracle settings.")
            if oracle.configure(oracle.select(tool, model, effort)):
                typer.echo("Saved your personal Oracle default.")
            else:
                typer.echo("Cancelled. Oracle settings unchanged.")
            return
        if model is not None or effort is not None:
            raise typer.BadParameter("Supply --tool with --model or --effort.")
        view = oracle.settings()
        if as_json:
            typer.echo(view.model_dump_json())
            return
        selected = oracle.describe(view.default) if view.default else "choose on first launch"
        typer.echo(literal(f"Oracle · {selected}"))
        typer.echo("Available tools · " + (", ".join(view.tools) or "none"))


def oracle_cmd(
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
            typer.echo(oracle.briefing(repo, offline=offline).model_dump_json(exclude_none=True))
            return
        if offline:
            raise typer.BadParameter("Use --offline with --json to read without launching AI.")
        alias = oracle.launch_scope(repo)
        view = oracle.settings() if tool is None else None
        if view and not view.default:
            if not view.tools:
                raise typer.BadParameter("Install an interactive AI tool first.")
            tool = view.tools[0]
            if len(view.tools) > 1:
                typer.echo("Available tools · " + ", ".join(view.tools))
                tool = typer.prompt("Oracle tool", default=tool.value, type=AIToolID)
            oracle.adapter_for(oracle.select(tool, model, effort))
            if not oracle.configure(oracle.select(tool, None, None)):
                typer.echo("Cancelled. Oracle settings unchanged.")
                return
        choice = oracle.select(tool, model, effort, view.default if view else None)
        typer.echo(
            literal(f"Oracle · {oracle.describe(choice)} · {alias or 'all registered projects'}")
        )
        raise typer.Exit(oracle.launch(choice, alias, question))
