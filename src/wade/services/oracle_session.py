"""Child entry point for one Oracle conversation in a browser terminal."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from wade.models.cockpit_oracle import OracleOperation
from wade.services import jobs, oracle
from wade.utils.hangup import leave_on_hangup


def main(job_id: str) -> int:
    job = jobs.load(Path.home(), job_id)
    # The developer approved this launch in the page, and only that action may carry it out.
    asked = job.request
    if job.owner != os.getppid() or not isinstance(asked, OracleOperation) or asked.save:
        raise SystemExit("Ask Oracle from wade ui, or run wade oracle.")
    return oracle.converse(asked.choice, asked.alias, asked.question)


if __name__ == "__main__":
    leave_on_hangup()
    raise SystemExit(main(*sys.argv[1:]))
