"""Start a local WADE cockpit, without installing a background service."""

from __future__ import annotations

import webbrowser
from contextlib import suppress

import typer

from wade.cli.activity import personal_errors
from wade.cli.daily import Offline, Repo
from wade.services import daily, time_planning
from wade.services.cockpit_server import CockpitServer


def ui_cmd(
    repo: Repo = None,
    offline: Offline = False,
    quota: str | None = typer.Option(None, "--quota", help="Include capacity for TOOL/MODEL."),
    no_open: bool = typer.Option(False, "--no-open", help="Print the private URL only."),
) -> None:
    """Open today's work, evidence and standup in the local browser."""
    with personal_errors():
        if repo is not None:
            daily.selection(repo)
        if quota is not None:
            time_planning.quota(quota, offline=True)  # Validate before opening the browser.
        with CockpitServer(repo, offline=offline, quota=quota) as ui:
            typer.echo("Private WADE cockpit · keep this link to yourself · Ctrl+C to stop")
            typer.echo(ui.url)
            if not no_open:
                try:
                    webbrowser.open(ui.url)
                except (webbrowser.Error, OSError):
                    typer.echo("Open the link above in your browser.")
            with suppress(KeyboardInterrupt):
                ui.serve_forever()
