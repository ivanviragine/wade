"""Terminal access to the same settings and discovery used in the cockpit."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import typer
import yaml
from pydantic import ValidationError

from wade.git.checkout import primary_checkout
from wade.models.defaults import Defaults
from wade.models.preferences import DirectoryQuery, Edit
from wade.models.project import StatusBoard
from wade.services import preferences, project_setup, user_defaults
from wade.ui.console import literal

config_app = typer.Typer(
    help="Inspect and propose settings or browse tracker statuses.", no_args_is_help=True
)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (json.JSONDecodeError, ValidationError):
        typer.echo("Use a valid JSON object or a nonempty discovery ID.", err=True)
        raise typer.Exit(1) from None
    except project_setup.SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None


def show_settings(text: str) -> None:
    for line in text.split("\n"):
        typer.echo(literal(line))


@config_app.command("defaults")
def defaults(
    scope: str = typer.Option("global", "--scope", help="global or local"),
    values: str | None = typer.Option(
        None, "--set", help="Replace this scope with JSON, or - for stdin."
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Inspect or review personal defaults. Local overrides live in the primary checkout."""
    if scope not in ("global", "local") or (as_json and values is not None):
        raise typer.BadParameter("Use --scope global or local. Reserve --json for inspection.")
    with _errors():
        root = primary_checkout(Path.cwd()) if scope == "local" else None
        layers = user_defaults.read(root)
        if values is None:
            view = layers.checkout if scope == "local" else layers.everywhere
            data = view.model_dump(mode="json", exclude_defaults=True, exclude_none=True)
            if as_json:
                typer.echo(json.dumps(data))
            else:
                show_settings(yaml.safe_dump(data, sort_keys=False))
            return
        selected = Defaults.model_validate_json(sys.stdin.read() if values == "-" else values)
        if not user_defaults.save(
            root, "local" if root else "global", selected, layers.revision, show_settings
        ):
            typer.echo("Cancelled. Personal defaults unchanged.")
            raise typer.Exit(1)
        typer.echo("Saved personal defaults.")


@config_app.command("show")
def show(as_json: bool = typer.Option(False, "--json")) -> None:
    """Show local settings or a fresh proposal, plus detected tools. Never runs a model."""
    with _errors():
        view = preferences.inspect(Path.cwd())
        if as_json:
            typer.echo(view.model_dump_json(exclude_none=True))
            return
        typer.echo(literal(f"{'Local' if view.existing else 'Suggested'} settings · {view.root}"))
        tools = ", ".join(t.tool for t in view.tools if t.installed)
        typer.echo(f"Detected tools · {tools or 'none'}")
        show_settings(yaml.safe_dump(view.settings, sort_keys=False))


@config_app.command("board")
def board(
    owner: str = typer.Option(..., "--owner"),
    number: int = typer.Option(..., "--number", min=1),
    kind: str = typer.Option("organization", "--kind", help="organization or user"),
    field: str = typer.Option("Status", "--field"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Read a GitHub project's single-select choices on this repository's host."""
    with _errors():
        try:
            target = StatusBoard.model_validate(
                {"owner": owner, "number": number, "kind": kind, "field": field}
            )
        except ValidationError:
            raise typer.BadParameter(
                "Use a GitHub owner, --kind organization or user, and a nonblank field name."
            ) from None
        response = preferences.board_options(Path.cwd(), target)
        if as_json:
            typer.echo(response.model_dump_json(exclude_none=True))
            return
        typer.echo(literal(f"{owner} project #{number} · {field}"))
        for item in response.items:
            typer.echo(literal(item.name))


@config_app.command("clickup")
def clickup(
    workspace: str | None = typer.Option(
        None, "--workspace", help="Show spaces in this workspace."
    ),
    space: str | None = typer.Option(None, "--space", help="Show lists in this space."),
    list_id: str | None = typer.Option(None, "--list", help="Show statuses on this list."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List accessible workspaces or browse a selected parent by its exact ID."""
    with _errors():
        response = preferences.discover(
            DirectoryQuery(workspace=workspace, space=space, list_id=list_id), path=Path.cwd()
        )
        if as_json:
            typer.echo(response.model_dump_json(exclude_none=True))
            return
        typer.echo("ClickUp · " + response.kind)
        for item in response.items:
            detail = (
                [item.name, item.type]
                if item.type or response.kind == "statuses"
                else [item.id, item.folder, item.name]
            )
            typer.echo(literal(" · ".join(v for v in detail if v)))


@config_app.command("propose")
def propose(
    patch: str = typer.Argument("{}", help="JSON merge patch or - for stdin. Null removes a key."),
    revision: str | None = typer.Option(
        None, "--revision", help="Require the revision from config show."
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Validate a change and save the latest preview without modifying the checkout."""
    with _errors():
        payload = json.loads(sys.stdin.read() if patch == "-" else patch)
        result = preferences.propose(Path.cwd(), Edit(revision=revision, patch=payload))
        if as_json:
            typer.echo(result.model_dump_json())
        else:
            show_settings(result.diff)
            typer.echo(f"Review and confirm in your terminal · {result.command}")


@config_app.command("apply")
def apply(key: str = typer.Argument(..., help="ID from config propose.")) -> None:
    """Review and approve the exact file in a terminal. Does not stage or commit."""
    with _errors():
        if not preferences.apply(Path.cwd(), key, show_settings):
            typer.echo("Cancelled. Local settings unchanged.")
            raise typer.Exit(1)
        typer.echo("Saved .wade.yml. Committed settings on the target branch take precedence.")
