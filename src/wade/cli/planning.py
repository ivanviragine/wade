"""Display a complete plan before the developer decides what to do with it."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import typer

from wade.models.job import Fact
from wade.models.planning import PlanOrder, PlanSession
from wade.models.run import PlanInput, PlanOffer, PlanRun
from wade.services import approval
from wade.services.delivery import (
    comitia,
    plan_input,
    plan_publication,
    plan_session,
    planning,
    summary,
)
from wade.services.project_setup import SETUP_ERRORS
from wade.ui import prompts
from wade.ui.console import literal, literal_lines


def read_input(files: list[Path], explanation: str = "") -> PlanInput:
    if Path("-") in files:
        if len(files) != 1:
            raise ValueError("Submit either one stdin plan or a set of named files.")
        return plan_input.read([], stdin=sys.stdin.read(2_000_001), explanation=explanation)
    return plan_input.read(files, explanation=explanation)


def _print(facts: tuple[Fact, ...]) -> None:
    for fact in facts:
        typer.echo(f"{fact.label}    {fact.value}")


def show(plan: PlanRun) -> None:
    _print(summary.plan_facts(plan))
    if plan.permission and plan.phase != "ready":
        limit = plan.permission
        action = "with draft PRs" if limit.drafts else "without drafts"
        typer.echo(
            literal(
                f"Publish up to {limit.limit} tasks in {limit.destination} "
                f"on {limit.base} {action} after review."
            )
        )
    for attempt in plan.attempts:
        if attempt.warning:
            typer.echo(literal(attempt.warning))
        for line in comitia.describe(attempt, plan.checkout):
            typer.echo(literal(line))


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
    session: PlanSession | None = None
    try:
        order = PlanOrder(
            brief=brief,
            issue=issue,
            base=base,
            recipe=recipe,
            options=options,
            estimates=tuple(estimates),
            resume=resume,
            publish=publish,
            drafts=drafts,
            limit=limit,
            inspect=preview or as_json,
        )
        plan_session.check(order)
        if files:
            order = order.model_copy(update={"supplied": read_input(files)})
        if (
            not (resume or issue or brief or files or estimates)
            and approval.can_confirm()
            and not as_json
        ):
            brief = prompts.input_prompt("What should this plan accomplish?")
            order = order.model_copy(update={"brief": brief})
        session = plan_session.prepare(Path.cwd(), order)
        plan, display = session.plan, session.display
        request = (
            plan_publication.offer(display, session.drafts, preview=True)
            if (preview or as_json) and session.publish and display.tasks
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
                _print(summary.offer_facts(display, request))
            _progress(display)
            typer.echo("Preview only. No planner, review or tracker write.")
            return
        if not resume:
            if not session.publish:
                typer.echo("Local planning only. No tracker writes, pushes or PRs.")
            elif not plan.permission:
                typer.echo("Publication requires a separate confirmation after review.")
            typer.echo(f"After starting, resume with wade plan --resume {plan.id}")

        def reviewed(plan: PlanRun) -> None:
            typer.echo(f"Plan {plan.id} · {plan.phase}")
            if plan.phase == "ready":
                done = (
                    "Plan reviewed."
                    if planning.reviewed(plan)
                    else ("Plan ready with incomplete review." if plan.recipe.plan_review else None)
                )
                typer.echo(done or "Plan review skipped by recipe.")

        def present(plan: PlanRun, offer: PlanOffer) -> None:
            reviewed(plan)
            _print(summary.offer_facts(plan, offer))

        plan = plan_session.execute(
            session, plan_session.command(order, tuple(map(str, files))), present
        )
        if plan.phase == "ready" and session.publish:
            if session.declined:
                typer.echo("Publication declined. The plan stays local.")
            _progress(plan)
            return
        reviewed(plan)
        if plan.phase == "ready":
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
        if session:
            _progress(session.plan)
        typer.echo(literal_lines(str(exc)), err=True)
        raise typer.Exit(1) from None
