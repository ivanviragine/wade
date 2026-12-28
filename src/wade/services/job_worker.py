"""Entry point for one browser action. The developer answers its prompts in the page."""

from __future__ import annotations

import sys
from pathlib import Path

import typer
from crossby.api import under_agent

from wade.models.cockpit_ask import AskOperation
from wade.models.cockpit_calendar import CalendarOperation
from wade.models.cockpit_projects import AddOperation
from wade.models.cockpit_settings import SetupOperation
from wade.models.job import Job, PlanOperation, TaskOperation
from wade.services import (
    cockpit_actions,
    cockpit_ask,
    cockpit_calendar,
    cockpit_launch,
    cockpit_plans,
    cockpit_settings,
    cockpit_tasks,
    jobs,
    new_repositories,
)
from wade.services.project_setup import SETUP_ERRORS
from wade.ui import prompts


def perform(job: Job) -> None:
    try:
        if isinstance(job.request, SetupOperation):
            job.message = cockpit_settings.perform(job.request)
        elif isinstance(job.request, PlanOperation):
            job.message = cockpit_plans.perform(job.request)
        elif isinstance(job.request, TaskOperation):
            job.message = cockpit_tasks.perform(job.request)
        elif isinstance(job.request, AskOperation):
            job.message = cockpit_ask.perform(job.request)
        elif isinstance(job.request, CalendarOperation):
            job.message = cockpit_calendar.perform(job.request)
        elif isinstance(job.request, AddOperation):
            job.message = new_repositories.perform(job.request)
        elif job.request.kind in ("start", "adopt"):
            job.message = cockpit_launch.perform(job.request)
        else:
            job.message = cockpit_actions.perform(job.request)
        job.state = "done"
    except KeyboardInterrupt as exc:
        jobs.end(job, exc)
    except (typer.Exit, typer.Abort, EOFError):
        job.message = "Cancelled. Work preserved."
        job.state = "stopped"
    except jobs.DeclinedError as exc:
        job.message = str(exc)
        job.state = "stopped"
    except SETUP_ERRORS as exc:
        job.message = str(exc)
        job.state = "failed"
    except Exception as exc:
        # A provider may have applied a change before its response failed.
        # The private log keeps the traceback. Never send it to the page.
        job.message = f"Interrupted ({type(exc).__name__}). Refresh to verify the current state."
        job.state = "failed"
        raise


def main(common: str, job_id: str) -> None:
    if under_agent():
        raise SystemExit("Start this action from wade ui in your own terminal.")
    with jobs.owned(Path(common), job_id) as job:
        prompts.answer_with(jobs.ask)
        try:
            perform(job)
        finally:
            prompts.answer_with(None)


if __name__ == "__main__":
    main(*sys.argv[1:])
