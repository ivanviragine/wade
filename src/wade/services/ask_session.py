"""Child entry point for one conversation in a browser terminal."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from wade.models.cockpit_ask import AskOperation
from wade.services import ask, jobs, repo_groups
from wade.utils.hangup import leave_on_hangup


def main(job_id: str) -> int:
    job = jobs.load(Path.home(), job_id)
    # The developer approved this launch in the page, and only that action may carry it out.
    asked = job.request
    if job.owner != os.getppid() or not isinstance(asked, AskOperation) or asked.save:
        raise SystemExit("Select Ask WADE in wade ui, or run wade ask.")
    scope = (
        repo_groups.bound_repository(asked.project)
        if asked.project and not asked.repository
        else asked.scope
    )
    os.environ[ask.PAGE_ENV] = job_id
    return ask.converse(
        asked.choice,
        scope,
        asked.question,
        registered=asked.registered,
        checkout=asked.checkout,
        pointers=asked.context,
    )


if __name__ == "__main__":
    leave_on_hangup()
    raise SystemExit(main(*sys.argv[1:]))
