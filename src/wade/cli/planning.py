"""Display a complete plan before the developer decides what to do with it."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import typer

from wade.cli.delivery import _person, _review
from wade.models.run import PlanInput, PlanRun
from wade.services import approval
from wade.services.delivery import plan_input, planning
from wade.services.project_setup import SETUP_ERRORS
from wade.ui import prompts
from wade.ui.console import literal


def read_input(files: list[Path], explanation: str = "") -> PlanInput:
    if Path("-") in files:
        if len(files) != 1:
            raise ValueError("Submit either one stdin plan or a set of named files.")
        return plan_input.read([], stdin=sys.stdin.read(2_000_001), explanation=explanation)
    return plan_input.read(files, explanation=explanation)


def show(plan: PlanRun) -> None:
    typer.echo(
        literal(
            f"{plan.recipe.name} · {plan.recipe.reason} · {plan.target.base} "
            f"at {plan.target.revision[:10]}"
        )
    )
    if plan.recipe.planner and not plan.bundle:
        typer.echo("Planner    " + literal(_person(plan.recipe.planner)))
    typer.echo("Plan review    " + literal(_review(plan.recipe.plan_review)))
    for item in plan.tasks:
        deps = " after " + ", ".join(item.depends_on) if item.depends_on else ""
        typer.echo(
            literal(f"{item.filename} · {item.title} · {item.complexity} → {item.base}{deps}")
        )


def plan_v2(
    brief: str,
    *,
    issue: str | None,
    base: str | None,
    recipe: str | None,
    files: list[Path],
    resume: str | None,
    preview: bool,
    as_json: bool,
) -> None:
    try:
        args = ["wade", "plan"]
        supplied = read_input(files) if files else None
        if resume:
            if brief or issue or base or recipe:
                raise ValueError("Resume the saved target and recipe. Use --from to revise it.")
            plan = planning.existing(Path.cwd(), resume)
            args.extend(["--resume", resume])
        else:
            if not issue and not brief and not files and approval.can_confirm() and not as_json:
                brief = prompts.input_prompt("What should this plan accomplish?")
            plan = planning.prepare(
                Path.cwd(), issue=issue, brief=brief, base=base, recipe=recipe, supplied=supplied
            )
            for flag, value in (("--issue", issue), ("--base", base), ("--recipe", recipe)):
                if value is not None:
                    args.extend([flag, value])
        for file in files:
            args.extend(["--from", str(file)])
        if brief:
            args.extend(["--", brief])
        display = plan
        if resume and supplied:
            display = plan.model_copy(deep=True)
            plan_input.assign(display, supplied)
        if as_json:
            typer.echo(
                display.model_dump_json(exclude={"methods", "controller", "origin", "ticket"})
            )
            return
        show(display)
        if preview:
            typer.echo("Preview only. No planner, review or tracker write.")
            return
        if not resume:
            typer.echo("Local planning only. No tracker writes, pushes or PRs.")
            typer.echo(f"After starting, resume with wade plan --resume {plan.id}")
        plan = planning.run_local(
            plan, shlex.join(args), resume=resume is not None, supplied=supplied if resume else None
        )
        typer.echo(f"Plan {plan.id} · {plan.phase}")
        if plan.phase == "ready":
            typer.echo(
                "Plan reviewed." if plan.recipe.plan_review else "Plan review skipped by recipe."
            )
            show(plan)
            typer.echo(f"Inspect the saved plan with wade plan --resume {plan.id} --json")
            if plan.task and plan.accepted:
                typer.echo(
                    "Continue with "
                    + literal(shlex.join(["wade", "implement", "--", plan.task.task_id]))
                )
        else:
            for line in plan.feedback.splitlines():
                typer.echo(literal(line))
            typer.echo(f"Continue with {planning.continuation(plan)}")
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
