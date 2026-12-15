"""Thin terminal and JSON views of a local handoff."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import typer

from wade.models.continuity import Checkpoint, Snapshot
from wade.services import continuity


def _literal(value: str) -> str:
    return "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in value)


def _error(exc: continuity.ContinuityError) -> None:
    typer.echo("\n".join(_literal(line) for line in str(exc).split("\n")), err=True)


def _describe(saved: Checkpoint) -> None:
    checkout = saved.snapshot.checkout
    ref = checkout.branch or "detached HEAD"
    task = saved.links.task
    pr = saved.links.pr
    typer.echo(f"Parked  {_literal(ref)}  ·  {(checkout.head or 'unborn')[:10]}")
    typer.echo(f"Folder  {_literal(str(checkout.path))}")
    if task:
        typer.echo(f"Task    {task.provider}  {_literal(task.task_id)}  ({_literal(task.scope)})")
    if pr:
        typer.echo(f"PR      {_literal(pr.repository)}#{pr.number}")
    if saved.last_check:
        typer.echo(f"Check   {_literal(saved.last_check)} (at park)")
    if saved.next_action:
        typer.echo(f"Next    {_literal(saved.next_action)}")


def _changes(state: Snapshot) -> None:
    count = len(state.changes) + state.omitted_paths
    if not count:
        typer.echo("Working tree clean")
        return
    typer.echo(f"{count} changed path{'s' if count != 1 else ''}  ·  index / working tree")
    for item in state.changes[:10]:
        old = f"{_literal(item.original_path)} → " if item.original_path else ""
        typer.echo(f"  {_literal(item.status)}  {old}{_literal(item.path)}")
    if len(state.changes) > 10:
        typer.echo(f"  … {len(state.changes) - 10} more listed in --json.")
    if state.omitted_paths:
        typer.echo(f"  {state.omitted_paths} paths omitted from the checkpoint.")


def park_cmd(
    next_action: str | None = typer.Option(None, "--next", help="What to do when you return."),
    as_json: bool = typer.Option(False, "--json", help="Print the saved checkpoint as JSON."),
) -> None:
    """Save a local checkpoint without touching staged or unstaged work."""
    try:
        saved = continuity.park(Path.cwd(), next_action=next_action)
    except continuity.ContinuityError as exc:
        _error(exc)
        raise typer.Exit(1) from None
    if as_json:
        typer.echo(saved.model_dump_json())
        return
    _describe(saved)
    _changes(saved.snapshot)
    typer.echo("Return with wade resume.")


def resume_cmd(
    task_id: str | None = typer.Argument(None, help="Exact task ID linked to the checkpoint."),
    pr: int | None = typer.Option(None, "--pr", min=1, help="Linked pull request number."),
    repo: str | None = typer.Option(None, "--repo", help="Path to a specific checkout."),
    branch: str | None = typer.Option(None, "--branch", help="Saved branch or detached commit."),
    as_json: bool = typer.Option(False, "--json", help="Print saved and current facts as JSON."),
) -> None:
    """Show where to continue local work, including changes since parking."""
    if repo == "":
        raise typer.BadParameter("Specify a checkout path.", param_hint="--repo")
    try:
        result = continuity.resume(
            Path(repo) if repo else Path.cwd(),
            task_id=task_id,
            pr=pr,
            branch=branch,
            exact_checkout=bool(repo),
        )
    except continuity.ContinuityError as exc:
        _error(exc)
        raise typer.Exit(1) from None
    if as_json:
        typer.echo(result.model_dump_json())
        return
    _describe(result.checkpoint)
    for message in result.notices:
        typer.echo(_literal(message))
    if result.current is None:
        typer.echo("At the time of parking")
        _changes(result.checkpoint.snapshot)
        return
    saved = result.checkpoint.snapshot
    if saved.omitted_paths or saved.changes != result.current.changes:
        typer.echo("When parked")
        _changes(saved)
        typer.echo("Now")
    _changes(result.current)
    folder = result.current.checkout.path
    if not Path.cwd().resolve().is_relative_to(folder) and str(folder).isprintable():
        typer.echo(f"Open    cd -- {shlex.quote(str(folder))}")
