"""Start a local WADE cockpit, without installing a background service."""

from __future__ import annotations

import threading
import webbrowser
from contextlib import suppress

import typer

from wade.cli.activity import personal_errors
from wade.cli.daily import Offline
from wade.cli.scopes import Project, Repo, chosen
from wade.services import job_views, personal, repo_groups, time_planning
from wade.services.cockpit_server import CockpitServer


def _open(url: str) -> None:
    # The private link is also printed for hosts without a graphical browser.
    with suppress(webbrowser.Error, OSError):
        webbrowser.open(url)


def ui_cmd(
    repo: Repo = None,
    project: Project = None,
    offline: Offline = False,
    quota: str | None = typer.Option(None, "--quota", help="Include capacity for TOOL/MODEL."),
    no_open: bool = typer.Option(False, "--no-open", help="Print the private URL only."),
) -> None:
    """Open today's work, settings, standup and Crossby usage in the local browser."""
    with personal_errors():
        view = chosen(repo, project)
        if repo is not None:
            personal.selection(repo)
        first = None
        if view and view.project is not None:
            repo_groups.covered(view)  # A reference to exact repositories must still fit.
            first = repo_groups.reference(view.project)
        if quota is not None:
            time_planning.quota(quota, offline=True)  # Validate before opening the browser.
        with CockpitServer(repo, offline=offline, quota=quota) as ui:
            typer.echo("Private WADE cockpit · open this link locally · Ctrl+C to stop")
            # The page starts with this project. Someone can choose another one there.
            url = f"{ui.url}.{first}" if first else ui.url
            typer.echo(url)
            if not no_open:
                # Some launchers wait for a page response or even for the tab to close.
                threading.Thread(target=_open, args=(url,), daemon=True).start()
            with suppress(KeyboardInterrupt):
                ui.serve_forever()
            running = sum(view.live for view in job_views.recent(repo).jobs)
            if running:
                noun = "action" if running == 1 else "actions"
                typer.echo(f"{running} {noun} still running. Open wade ui again or see wade jobs.")
