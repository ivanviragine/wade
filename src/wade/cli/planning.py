"""Display a complete plan before the developer decides what to do with it."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import typer

from wade.cli.delivery import _person, _review
from wade.models.run import PlanInput, PlanOffer, PlanRun
from wade.services import approval, delivery_preview, requirements
from wade.services.delivery import plan_input, plan_publication, planning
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
    for document in plan.requirements:
        typer.echo("Requirements    " + literal(requirements.summary(document)))
    if plan.permission and plan.phase != "ready":
        limit = plan.permission
        action = "with draft PRs" if limit.drafts else "without drafts"
        typer.echo(
            literal(
                f"Publish up to {limit.limit} tasks in {limit.destination} "
                f"on {limit.base} {action} after review."
            )
        )
    if plan.recipe.planner and not plan.bundle:
        typer.echo("Planner    " + literal(_person(plan.recipe.planner)))
        if "plan_cleanup" in plan.methods:
            method = plan.target.config.methods.plan_cleanup
            typer.echo(f"Plan cleanup   {literal(str(method))} · by planner")
    if plan.options:
        typer.echo("Comitia decision-debate · " + literal(" / ".join(plan.options)))
    if plan.approach:
        typer.echo("Selected approach    " + literal(plan.approach))
    typer.echo("Plan review    " + literal(_review(plan.recipe.plan_review)))
    for attempt in plan.attempts:
        panel = attempt.comitia
        if panel and panel.run_id:
            typer.echo(
                literal(
                    f"Comitia {panel.recipe} · {attempt.outcome} · "
                    f"comitia report {panel.run_id} in {plan.checkout}"
                )
            )
            for difference in panel.disagreements:
                typer.echo("Disagreement    " + literal(difference.describe()))
    for item in plan.tasks:
        for document in item.requirements:
            typer.echo(literal(f"{item.filename} · {requirements.summary(document)}"))
        deps = " after " + ", ".join(item.depends_on) if item.depends_on else ""
        typer.echo(
            literal(f"{item.filename} · {item.title} · {item.complexity} → {item.base}{deps}")
        )


def _publication(plan: PlanRun, request: PlanOffer) -> None:
    typer.echo(literal("Destination    " + request.destination))
    if request.parent:
        typer.echo(literal(f"Parent    {request.parent.task_id} stays open for {plan.target.base}"))
    for item in request.tasks:
        action = (
            f"Reuse {item.existing.task_id} with current estimate" if item.existing else "Create"
        )
        deps = " after " + ", ".join(item.depends_on) if item.depends_on else ""
        typer.echo(
            literal(
                f"{action} {item.filename} · {item.title} · {item.complexity} "
                f"· {item.recipe} → {item.base}{deps}"
            )
        )
    typer.echo(
        "Empty drafts only. No PR review requests." if request.drafts else "No branches or PRs."
    )


def _progress(plan: PlanRun) -> None:
    progress = plan.publication
    if not progress:
        return
    typer.echo("Published" if progress.complete else "Publication in progress")
    for item in progress.offer.tasks:
        key = progress.created.get(item.filename)
        draft = progress.drafts.get(item.filename)
        label = key.task_id if key and item.filename in plan.accepted else "pending"
        if progress.offer.drafts:
            label += f" · draft #{draft.pr.number}" if draft else " · draft pending"
        typer.echo(literal(item.filename + " → " + label))
        if key and progress.complete:
            typer.echo(literal(shlex.join(["wade", "implement", "--", key.task_id])))


def plan_v2(
    brief: str,
    *,
    issue: str | None,
    base: str | None,
    recipe: str | None,
    files: list[Path],
    options: tuple[str, ...],
    resume: str | None,
    publish: bool,
    drafts: bool,
    limit: int | None,
    estimates: list[str],
    preview: bool,
    as_json: bool,
) -> None:
    plan: PlanRun | None = None
    try:
        args = ["wade", "plan"]
        if limit is not None and resume:
            raise ValueError(
                "Use --publish-up-to at the start of planning, or --publish on resume."
            )
        if limit is not None:
            args.extend(["--publish-up-to", str(limit)])
        elif publish:
            args.append("--publish")
        if drafts:
            args.append("--drafts")
        for option in options:
            args.extend(["--discuss", option])
        for change in estimates:
            args.extend(["--estimate", change])
        supplied = read_input(files) if files else None
        if estimates and supplied:
            supplied = plan_input.estimates(supplied, estimates)
        if resume:
            if brief or issue or base or recipe or options:
                raise ValueError("Resume the saved target and recipe. Use --from to revise it.")
            saved = planning.existing(Path.cwd(), resume)
            delivery_preview.check_visibility(saved)
            plan = saved
            args.extend(["--resume", resume])
            if estimates and not supplied:
                if not plan.bundle:
                    raise ValueError("Supply a plan before adjusting estimates.")
                supplied = plan_input.estimates(PlanInput(bundle=plan.bundle), estimates)
            if publish and plan.publication and supplied and supplied.bundle == plan.bundle:
                supplied = None  # Retrying the same publication, not editing a saved plan.
            if (
                plan.permission
                and not (publish or supplied or preview or as_json)
                and plan.phase != "ready"
            ):
                # Continue an unfinished preapproved planner. An explicit --publish
                # selects tasks only unless --drafts was also supplied.
                publish = True
                drafts = plan.permission.drafts
        else:
            if estimates and not supplied:
                raise ValueError("Use --estimate with --from or --resume.")
            if not issue and not brief and not files and approval.can_confirm() and not as_json:
                brief = prompts.input_prompt("What should this plan accomplish?")
            plan = planning.prepare(
                Path.cwd(),
                issue=issue,
                brief=brief,
                base=base,
                recipe=recipe,
                supplied=supplied,
                options=options,
            )
            if limit is not None:
                plan.permission = plan_publication.permission(plan, limit, drafts)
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
        request = (
            plan_publication.offer(display, drafts)
            if (preview or as_json) and publish and display.tasks
            else None
        )
        if as_json:
            import json

            data = display.model_dump(
                mode="json",
                context="preview",
                exclude={"methods", "controller", "origin", "ticket"},
            )
            if request:
                data["offer"] = request.model_dump(mode="json", context="preview")
            typer.echo(json.dumps(data, ensure_ascii=False))
            return
        show(display)
        if preview:
            if request:
                _publication(display, request)
            _progress(display)
            typer.echo("Preview only. No planner, review or tracker write.")
            return
        if not resume:
            if not publish:
                typer.echo("Local planning only. No tracker writes, pushes or PRs.")
            elif not plan.permission:
                typer.echo("Publication requires a separate confirmation after review.")
            typer.echo(f"After starting, resume with wade plan --resume {plan.id}")
        plan = planning.run_local(
            plan, shlex.join(args), resume=resume is not None, supplied=supplied if resume else None
        )
        typer.echo(f"Plan {plan.id} · {plan.phase}")
        if plan.phase == "ready":
            typer.echo(
                "Plan reviewed." if plan.recipe.plan_review else "Plan review skipped by recipe."
            )
            if publish:
                request = plan_publication.offer(plan, drafts)
                _publication(plan, request)
                if not plan_publication.publish(plan, request):
                    typer.echo("Publication declined. The plan stays local.")
                _progress(plan)
                return
            show(plan)
            _progress(plan)
            if not plan.publication:
                typer.echo(f"Publish with wade plan --resume {plan.id} --publish")
                typer.echo("Add --drafts for empty draft PRs.")
            typer.echo(f"Inspect the saved plan with wade plan --resume {plan.id} --json")
            if plan.task and plan.accepted and not plan.publication:
                typer.echo(
                    "Continue with "
                    + literal(shlex.join(["wade", "implement", "--", plan.task.task_id]))
                )
        else:
            for line in plan.feedback.splitlines():
                typer.echo(literal(line))
            typer.echo(f"Continue with {planning.continuation(plan)}")
    except SETUP_ERRORS as exc:
        if plan:
            _progress(plan)
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
