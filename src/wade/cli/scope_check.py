"""Check a branch's scope or act on a single proposed follow-up."""

from __future__ import annotations

import json

import typer

from wade.services import continuity, scope_check
from wade.services.project_setup import SETUP_ERRORS
from wade.ui.console import literal


def _render(text: str) -> str:
    return "\n".join(literal(line) for line in text.split("\n"))


def scope_check_cmd(
    task_id: str | None = typer.Argument(
        None, help="Exact task ID. Defaults to this checkout's run or link."
    ),
    repo: str | None = typer.Option(None, "--repo", help="Checkout path or registered alias."),
    base: str | None = typer.Option(None, "--base", help="Remote branch for comparison."),
    tool: str | None = typer.Option(None, "--tool", help="Crossby reviewer, e.g. claude or codex."),
    create: str | None = typer.Option(
        None, "--create", help="Review a proposed task and confirm creation."
    ),
    snooze: str | None = typer.Option(None, "--snooze", help="Hide a suggestion for one day."),
    dismiss: str | None = typer.Option(
        None, "--dismiss", help="Dismiss a suggestion on this evidence."
    ),
    preview: bool = typer.Option(
        False, "--preview", help="Show inputs or a proposed task without acting."
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Read-only preview and any saved comparison."
    ),
) -> None:
    """Compare the current work with a task, plan and linked requirements."""
    try:
        path, _ = continuity.resume_target(repo)
        choices = [
            (name, value)
            for name, value in (("create", create), ("snooze", snooze), ("dismiss", dismiss))
            if value is not None
        ]
        if choices:
            if len(choices) != 1 or task_id or base or tool:
                raise ValueError(
                    "Select one suggestion by ID, without changing its task, base or tool."
                )
            action, identity = choices[0]
            result = scope_check.act(path, identity, action, preview=preview or as_json)
            typer.echo(json.dumps({"message": result}) if as_json else _render(result))
            return
        check = scope_check.compare(path, task_id, base, tool, preview=preview or as_json)
        if as_json:
            typer.echo(check.model_dump_json())
            return
        typer.echo(_render(scope_check.describe(check)))
        if not check.summary:
            typer.echo("Preview only. No review or tracker change.")
            return
        typer.echo(_render(check.summary))
        for item in check.follow_ups:
            if item.created or item.dismissed or (item.until and item.until > scope_check.now()):
                continue
            typer.echo(
                _render(
                    f"{item.id} · {item.draft.title} · {item.draft.complexity}\n"
                    f"{item.draft.evidence}\n{item.draft.body}"
                )
            )
            typer.echo(literal(scope_check.command(check, "--create", item.id)))
        typer.echo("No tracker changes. Use --snooze ID or --dismiss ID for a suggestion.")
    except BlockingIOError:
        typer.echo("A scope check or follow-up is in progress. Use --preview or retry.", err=True)
        raise typer.Exit(1) from None
    except SETUP_ERRORS as exc:
        typer.echo(_render(str(exc)), err=True)
        raise typer.Exit(1) from None
