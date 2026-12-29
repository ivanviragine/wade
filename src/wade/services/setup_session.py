"""Interactive setup in the checkout that the developer approved."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from wade.git.checkout import checkout_locations
from wade.models.cockpit_settings import GuideSetup, SetupOperation
from wade.services import ask, cockpit_settings, jobs, personal_skills, preferences
from wade.services.delivery import runtime
from wade.utils.hangup import leave_on_hangup
from wade.utils.templates import load_prompt_template


def main(job_id: str) -> int:
    root, common = checkout_locations(Path.cwd())
    job = jobs.load(common, job_id)
    op = job.request
    if (
        job.owner != os.getppid()
        or not isinstance(op, SetupOperation)
        or not isinstance(op.request, GuideSetup)
        or (root, common) != (op.root, op.common_dir)
    ):
        raise SystemExit("Start guided setup from wade ui.")
    choice = op.request.choice
    adapter = ask.adapter_for(choice)
    prompt = load_prompt_template("setup.md").format(skill=personal_skills.setup_skill())
    cockpit_settings.verify_guide(op, op.request)
    os.environ[preferences.SETUP_SESSION] = job.id
    code = adapter.launch(
        working_dir=root,
        prompt=prompt,
        model=choice.model,
        effort=runtime.effort(choice),
        owned_process=True,
    )
    return 128 - code if code < 0 else code


if __name__ == "__main__":
    leave_on_hangup()
    raise SystemExit(main(*sys.argv[1:]))
