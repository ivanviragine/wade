"""Stand-in for one detached browser job. Everything but its action is real."""

from __future__ import annotations

import sys
from pathlib import Path

from wade.models.job import JobRequest
from wade.services import approval, cockpit_actions, cockpit_launch, job_worker
from wade.services.delivery import terminal
from wade.ui import prompts

common, job_id, action, folder = sys.argv[1:]

# A tool that ignores a closing terminal, started the way WADE starts a writer.
_TOOL = """
import os, sys
from crossby.utils.owned_launch import run_owned
from wade.utils.hangup import leave_on_hangup
leave_on_hangup()
script = "trap '' HUP TERM; echo $$ > pid; while :; do sleep 0.1; done"
sys.exit(run_owned(["/bin/sh", "-c", script], os.getcwd(), None))
"""

# Comitia dies on a hangup, yet closes its reviewers when asked to terminate.
_PANEL = """
import signal, subprocess, sys
reviewer = subprocess.Popen(["sleep", "600"], start_new_session=True)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
try:
    open("pid", "w").write(str(reviewer.pid))
    reviewer.wait()
finally:
    reviewer.kill()
    reviewer.wait()
"""


def perform(_: JobRequest) -> str:
    if action == "ask":
        prompts.note("Some context")
        text = prompts.input_prompt("What should it do?")
        Path(folder, "answer").write_text(text)
    elif action == "panel":
        shield = [sys.executable, "-I", "-m", "wade.utils.hangup"]
        terminal.converse([*shield, sys.executable, "-c", _PANEL], Path(folder), can_finish=False)
    else:
        terminal.converse([sys.executable, "-c", _TOOL], Path(folder))
    return "Finished"


# The suite itself often runs under a coding agent.
job_worker.under_agent = approval.under_agent = lambda: False
if action != "real":
    cockpit_actions.perform = cockpit_launch.perform = perform
job_worker.main(common, job_id)
