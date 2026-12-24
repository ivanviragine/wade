"""Child entry point for one Frankie conversation in a browser terminal."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from wade.models.cockpit_frankie import FrankieOperation
from wade.services import frankie, jobs
from wade.utils.hangup import leave_on_hangup


def main(job_id: str) -> int:
    job = jobs.load(Path.home(), job_id)
    # The developer approved this launch in the page, and only that action may carry it out.
    asked = job.request
    if job.owner != os.getppid() or not isinstance(asked, FrankieOperation) or asked.save:
        raise SystemExit("Ask Frankie from wade ui, or run wade frankie.")
    return frankie.converse(asked.choice, asked.alias, asked.question)


if __name__ == "__main__":
    leave_on_hangup()
    raise SystemExit(main(*sys.argv[1:]))
