"""Terminal rendering for project setup and delivery."""

from __future__ import annotations

from pathlib import Path

import typer

from wade.models.recipe import Participant, Preview, ReviewChoice
from wade.services.delivery.handoff import submit
from wade.services.delivery_preview import preview
from wade.services.project_setup import SETUP_ERRORS
from wade.ui.console import literal


def submit_cmd(
    explain: str = typer.Option("", "--explain", help="Explain a correction or dispute."),
    as_json: bool = typer.Option(False, "--json", help="Print the controller reply as JSON."),
) -> None:
    """Submit work to your existing WADE controller or retrieve the previous reply."""
    try:
        result = submit(Path.cwd(), explanation=explain)
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
    if as_json:
        typer.echo(result.model_dump_json())
    else:
        typer.echo(f"{result.kind} · {literal(result.message)}")


def _person(choice: Participant) -> str:
    return " / ".join(value for value in (choice.tool, choice.model, choice.effort) if value)


def _review(choice: ReviewChoice | None) -> str:
    if not choice:
        return "skip"
    parts = [str(choice.runner)]
    if choice.reviewer:
        parts.append(_person(choice.reviewer))
    if choice.profile:
        parts.append(choice.profile)
    if choice.runner == "github":
        if not choice.bots and not choice.reviewers:
            return "optional" if choice.optional else "Open for human review"
        parts.append(", ".join((*choice.reviewers, *choice.bots)))
        parts.append("confirm before requesting")
    if choice.optional:
        parts.append("optional")
    elif choice.required and not choice.reviewer:
        parts.append("required")
    parts.append(f"{choice.max_rounds} round{'s' if choice.max_rounds != 1 else ''} max")
    if choice.runner == "wade":
        parts.append("one possible focused recheck per round")
    return " · ".join(parts)


def display_preview(result: Preview) -> None:
    task, target, recipe = result.task, result.target, result.recipe
    config = target.config
    source = "approved initial setup" if target.source == "init" else f"origin/{target.base}"
    typer.echo(f"Task     {literal(task.id)} · {literal(task.title)}")
    typer.echo(
        f"Target   {literal(target.base)} at {target.revision[:10]} · {target.reason} · ready PR"
    )
    typer.echo(f"Rules    {literal(source)}")
    typer.echo(f"Recipe   {recipe.name} · {recipe.complexity or 'unknown'} · {recipe.reason}")
    if recipe.planner:
        hint = (
            "plan review required"
            if "plan_review" in config.project.required_reviews
            else "--use-brief skips new planning"
        )
        typer.echo(f"Plan     {literal(_person(recipe.planner))} · {hint}")
        typer.echo(f"Plan review    {literal(_review(recipe.plan_review))}")
    else:
        typer.echo("Plan     " + ("reuse accepted plan" if result.plan else "work from the brief"))
    typer.echo(f"Writer   {literal(_person(recipe.writer))} · {recipe.max_repairs} repairs max")
    for label, commands in (
        ("Setup", config.project.setup),
        ("Checks", config.checks.code),
    ):
        if commands:
            typer.echo(f"{label:9}{literal(' · '.join(commands))}")
    if not config.checks.code:
        typer.echo("Checks   No code checks configured")
    docs = ("Assess changes before publishing", *config.checks.docs)
    typer.echo(f"Docs     {literal(' · '.join(docs))}")
    typer.echo(f"Before push    {literal(_review(recipe.implementation_review))}")
    typer.echo(f"On ready PR    {literal(_review(recipe.pr_review))}")


def show_preview(
    task_id: str,
    *,
    base: str | None,
    recipe: str | None,
    use_brief: bool,
    as_json: bool,
) -> None:
    try:
        result = preview(Path.cwd(), task_id, base=base, recipe=recipe, use_brief=use_brief)
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
    if as_json:
        typer.echo(result.model_dump_json())
    else:
        display_preview(result)
        typer.echo("Preview only. No writer, check or review started.")
