"""Shared options for checking project and personal setup."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from crossby.models.ai import AIToolID

from wade.services import prerequisites
from wade.ui.console import literal_lines

CheckOnly = Annotated[
    bool, typer.Option("--check-only", help="Inspect prerequisites without changing setup.")
]
Accounts = Annotated[
    bool, typer.Option("--accounts", help="Also request AI account and GitHub sign-in signals.")
]
CheckJSON = Annotated[
    bool, typer.Option("--json", help="Print machine-readable results with --check-only.")
]


def show_checks(
    path: Path,
    *,
    check_only: bool,
    accounts: bool,
    as_json: bool,
    ai: AIToolID | None = None,
) -> None:
    if as_json and not check_only:
        raise typer.BadParameter("Use --json with --check-only.")
    report, message = prerequisites.inspect(path, ai=ai, accounts=accounts, versions=check_only)
    if as_json:
        typer.echo(
            json.dumps(report if report is not None else {"product": "wade", "error": message})
        )
    else:
        typer.echo(literal_lines(message))
    if check_only:
        # A completed report may contain unavailable features. Only a failed probe is an error.
        raise typer.Exit(0 if report is not None else 1)
