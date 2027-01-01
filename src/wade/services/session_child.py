"""Child entry point that continues one saved session in a browser terminal."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from crossby.ai_tools.base import AbstractAITool
from crossby.utils.process import run_with_transcript

from wade.models.job import JobRequest
from wade.services import jobs
from wade.services.delivery.records import DeliveryError
from wade.utils.hangup import leave_on_hangup


def main(common: str, job_id: str) -> int:
    job = jobs.load(Path(common), job_id)
    # The developer approved this session in the page, and only that action may open it.
    asked = job.request
    if job.owner != os.getppid() or not isinstance(asked, JobRequest) or not asked.session:
        raise SystemExit("Select Continue beside a session in wade ui.")
    wanted = asked.session
    adapter = AbstractAITool.get(wanted.tool)
    command = adapter.build_resume_command(wanted.id, working_dir=wanted.folder)
    if not command or not command[0]:
        raise DeliveryError("This tool is not installed here, or cannot continue a session.")
    env = adapter.build_launch_environment()
    code = run_with_transcript(
        command, None, cwd=wanted.folder, env={**os.environ, **env} if env else None, owned=True
    )
    # Crossby returns a negative signal number. Shells expect 128 + signal.
    return 128 - code if code < 0 else code


if __name__ == "__main__":
    leave_on_hangup()
    raise SystemExit(main(*sys.argv[1:]))
