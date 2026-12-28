"""Child entry point for one ordinary interactive Crossby session."""

from __future__ import annotations

import os
import shlex
import sys
import time
from pathlib import Path

from crossby.ai_tools import AbstractAITool

from wade.git import candidate
from wade.git.checkout import checkout_locations
from wade.models.run import Run
from wade.services import requirements
from wade.services.delivery import records, runtime
from wade.services.delivery.records import DeliveryError
from wade.ui.console import literal
from wade.utils.hangup import leave_on_hangup
from wade.utils.templates import load_prompt_template


def instructions(run: Run) -> str:
    task = run.preview.task
    plan = run.preview.plan
    test = run.test_first
    red = (
        load_prompt_template("test-handoff.md").format(
            command=test.command, failure=test.expected_failure, paths=", ".join(test.paths)
        )
        if test and test.observed
        else None
    )
    return load_prompt_template("delivery-writer.md").format(
        knowledge=runtime.knowledge_note(
            (run.trusted or run.preview.target).config.knowledge.enabled
        ),
        park=shlex.join([sys.executable, "-I", "-m", "wade", "park", "--question"]),
        submit=shlex.join([sys.executable, "-I", "-m", "wade", "submit"]),
        method=run.methods["writer"],
        cleanup=runtime.cleanup_note(run.methods, "implementation_cleanup"),
        task=requirements.material(
            f"{task.id} · {task.title}\n\n{task.body}", run.preview.requirements
        ),
        plan=f"## Accepted plan\n\n{plan.content}" if plan else "",
        context="\n\n".join(
            item
            for item in (
                red,
                run.instructions,
                run.next_action,
                run.reply.message if run.reply and run.reply.kind == "repair" else None,
            )
            if item
        ),
    )


def launch(run_id: str) -> int:
    checkout, common = checkout_locations(Path.cwd())
    for _ in range(100):
        run = records.load(common, run_id)
        if run.controller != os.getppid() or run.phase != "writing" or run.checkout != checkout:
            break
        if run.writer == os.getpid():
            candidate.inspect(run)
            if run.test_first and run.test_first.observed:
                test = run.test_first
                print(
                    literal(f"Verified failing test · {test.command} · {test.expected_failure}"),
                    file=sys.stderr,
                    flush=True,
                )
            author = run.preview.recipe.writer
            return runtime.interactive(
                run,
                AbstractAITool.get(author.tool),
                working_dir=checkout,
                model=author.model,
                effort=runtime.effort(author),
                prompt=instructions(run),
                owned_process=True,
            )
        time.sleep(0.05)  # Parent must persist the child identity before the tool can run.
    raise DeliveryError("Writer launch is no longer assigned to this checkout.")


if __name__ == "__main__":
    leave_on_hangup()
    sys.exit(launch(sys.argv[1]))
