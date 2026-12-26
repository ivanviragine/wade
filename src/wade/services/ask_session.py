"""Child entry point for one conversation in a browser terminal."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from wade.models.cockpit_ask import AskOperation
from wade.services import ask, jobs
from wade.utils.hangup import leave_on_hangup


def main(job_id: str) -> int:
    job = jobs.load(Path.home(), job_id)
    # The developer approved this launch in the page, and only that action may carry it out.
    asked = job.request
    if job.owner != os.getppid() or not isinstance(asked, AskOperation) or asked.save:
        raise SystemExit("Select Ask WADE in wade ui, or run wade ask.")
    return ask.converse(asked.choice, asked.alias, asked.question)


if __name__ == "__main__":
    leave_on_hangup()
    raise SystemExit(main(*sys.argv[1:]))
