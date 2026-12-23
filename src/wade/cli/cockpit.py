"""Start a local WADE cockpit, without installing a background service."""

from __future__ import annotations

import threading
import webbrowser
from contextlib import suppress

import typer

from wade.cli.activity import apply_registration, personal_errors
from wade.cli.daily import Offline, Repo
from wade.cli.delivery import display_preview
from wade.cli.preferences import show_settings
from wade.models.cockpit import Operation, Outcome
from wade.models.cockpit_settings import SetupOperation
from wade.services import cockpit_actions, cockpit_settings, daily, time_planning
from wade.services.cockpit_server import CockpitServer, ForegroundOperation
from wade.services.project_setup import SETUP_ERRORS
from wade.ui.console import literal


def _open(url: str) -> None:
    # The private link is also printed for hosts without a graphical browser.
    with suppress(webbrowser.Error, OSError):
        webbrowser.open(url)


def _execute(op: ForegroundOperation) -> Outcome:
    try:
        if not isinstance(op, Operation):
            typer.echo(
                literal(f"Settings · {op.project.root}")
                if isinstance(op, SetupOperation)
                else "Oracle"
            )
            outcome = cockpit_settings.foreground(
                op,
                show_settings,
                lambda change, args: apply_registration(change, args, confirm=True),
            )
        else:
            typer.echo(literal(f"{op.control.project} · {op.control.label}"))
            outcome = cockpit_actions.foreground(op, display_preview)
    except (typer.Exit, typer.Abort, EOFError):
        outcome = Outcome(message="Prompt cancelled. Refresh to see the current work.")
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        return Outcome(message="Check the WADE terminal, then refresh before trying again.")
    except Exception as exc:
        # Keep a single failed action from tearing down other tabs. A provider
        # may have applied a change before its response failed.
        typer.echo(f"Action interrupted ({type(exc).__name__}).", err=True)
        return Outcome(message="Action interrupted. Refresh to verify the current state.")
    typer.echo(literal(outcome.message))
    return outcome


def ui_cmd(
    repo: Repo = None,
    offline: Offline = False,
    quota: str | None = typer.Option(None, "--quota", help="Include capacity for TOOL/MODEL."),
    no_open: bool = typer.Option(False, "--no-open", help="Print the private URL only."),
) -> None:
    """Open today's work, project settings, standup and Crossby usage in the local browser."""
    with personal_errors():
        if repo is not None:
            daily.selection(repo)
        if quota is not None:
            time_planning.quota(quota, offline=True)  # Validate before opening the browser.
        with CockpitServer(repo, offline=offline, quota=quota) as ui:
            typer.echo("Private WADE cockpit · open this link locally · Ctrl+C to stop")
            typer.echo(ui.url)
            if not no_open:
                # Some launchers wait for a page response or even for the tab to close.
                threading.Thread(target=_open, args=(ui.url,), daemon=True).start()
            with suppress(KeyboardInterrupt):
                ui.run(_execute)
