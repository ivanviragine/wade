"""Terminal rendering for project setup and delivery."""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Annotated

import typer

from wade.models.recipe import Participant, Preview, ReviewChoice
from wade.models.run import Reply, StatusAction
from wade.services import requirements
from wade.services.delivery.adoption import Offer, existing_work
from wade.services.delivery.handoff import submit
from wade.services.delivery_preview import preview
from wade.services.project_setup import SETUP_ERRORS
from wade.ui.console import literal


def submit_cmd(
    explain: str = typer.Option("", "--explain", help="Explain a correction or dispute."),
    plans: Annotated[
        list[Path] | None,
        typer.Option("--plan", help="Explicit plan file, or - for stdin. Repeat for a bundle."),
    ] = None,
    fixed: Annotated[
        list[str] | None,
        typer.Option("--fixed", help="Feedback item and evidence, e.g. 1=added a test."),
    ] = None,
    dispute: Annotated[
        list[str] | None,
        typer.Option(
            "--dispute", help="Feedback item and counterevidence, e.g. 2=already checked."
        ),
    ] = None,
    as_json: bool = typer.Option(False, "--json", help="Print the controller reply as JSON."),
) -> None:
    """Submit work to your existing WADE controller or retrieve the previous reply."""
    from wade.services.delivery import feedback

    try:
        if plans:
            from wade.cli.planning import read_input
            from wade.services.delivery import plan_input

            if fixed or dispute:
                raise ValueError("Use --fixed and --dispute only for PR feedback.")
            value = read_input(plans, explain)
            result = Reply(kind="progress", message=plan_input.submit(Path.cwd(), value))
        else:
            result = submit(
                Path.cwd(),
                explanation=explain,
                responses=feedback.parse(fixed or [], dispute or []),
            )
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
    if as_json:
        typer.echo(result.model_dump_json())
    else:
        display_reply(result)


def display_reply(result: Reply) -> None:
    message = "\n".join(literal(line) for line in result.message.split("\n"))
    typer.echo(f"{result.kind} · {message}")


def _person(choice: Participant) -> str:
    return " / ".join(value for value in (choice.tool, choice.model, choice.effort) if value)


def _review(choice: ReviewChoice | None) -> str:
    if not choice:
        return "skip"
    parts = [str(choice.runner)]
    if choice.reviewer:
        parts.append(_person(choice.reviewer))
    if choice.profile:
        parts.append(choice.profile)
    if choice.runner == "github":
        if not choice.bots and not choice.reviewers:
            return "optional" if choice.optional else "Open for human review"
        parts.append(", ".join((*choice.reviewers, *choice.bots)))
        if choice.automatic:
            parts.append("observe only " + ", ".join(choice.automatic))
        if choice.reviewers or set(choice.bots) - set(choice.automatic):
            parts.append("confirm before requesting")
    if choice.optional:
        parts.append("optional")
    elif choice.required and not choice.reviewer:
        parts.append("required")
    parts.append(f"{choice.max_rounds} round{'s' if choice.max_rounds != 1 else ''} max")
    if choice.runner == "wade":
        parts.append("one possible focused recheck per round")
    elif choice.runner == "comitia":
        parts.append("each follow-up runs the full panel")
    elif choice.runner == "magoo":
        parts.append("each follow-up runs the full method · no posting")
    return " · ".join(parts)


def display_preview(result: Preview, *, reuse: bool = False, draft: bool = False) -> None:
    from wade.services.delivery.publication import reference

    task, target, recipe = result.task, result.target, result.recipe
    config = target.config
    source = "approved initial setup" if target.source == "init" else f"origin/{target.base}"
    typer.echo(f"Task     {literal(result.custom_id or task.id)} · {literal(task.title)}")
    for document in result.requirements:
        typer.echo("Requirements    " + literal(requirements.summary(document)))
    readiness = "draft PR" if draft else "ready PR"
    typer.echo(
        f"Target   {literal(target.base)} at {target.revision[:10]} · {target.reason} · {readiness}"
    )
    if result.scaffold:
        typer.echo(
            f"Draft    Update PR #{result.scaffold.pr.number} from {result.scaffold.head[:10]}"
        )
        if not result.plan:
            typer.echo(
                "         Remove the earlier plan from the PR and deliver against the brief."
            )
    typer.echo(f"PR link  {literal(reference(result))}")
    typer.echo(f"Rules    {literal(source)}")
    typer.echo(f"Recipe   {recipe.name} · {recipe.complexity or 'unknown'} · {recipe.reason}")
    if recipe.planner:
        hint = (
            "plan review required"
            if "plan_review" in config.project.required_reviews
            else "--use-brief skips new planning"
        )
        typer.echo(f"Plan     {literal(_person(recipe.planner))} · {hint}")
        typer.echo(f"Plan cleanup   {literal(str(config.methods.plan_cleanup))} · by planner")
        typer.echo(f"Plan review    {literal(_review(recipe.plan_review))}")
    else:
        typer.echo("Plan     " + ("reuse accepted plan" if result.plan else "work from the brief"))
    if recipe.test_writer:
        typer.echo(
            f"Test first    {literal(_person(recipe.test_writer))}"
            " · run proposed tests before implementation and verify failure"
        )
    if recipe.alternatives:
        first, second = recipe.alternatives
        typer.echo(
            f"Compare  A · {literal(_person(first))}   B · {literal(_person(second))}\n"
            "         Two parallel calls on separate local branches. Cost unknown.\n"
            "         Choose one before checks and review, or keep both for later."
        )
    role = "Repair writer" if recipe.alternatives else "Writer"
    typer.echo(f"{role}   {literal(_person(recipe.writer))} · {recipe.max_repairs} repairs max")
    owner = "by each author" if recipe.alternatives else "by writer"
    typer.echo(f"Code cleanup   {literal(str(config.methods.implementation_cleanup))} · {owner}")
    if recipe.docs_writer:
        typer.echo(
            f"Documentation writer    {literal(_person(recipe.docs_writer))}"
            " · only for missing docs, within the repair limit"
        )
    if reuse and config.project.setup:
        typer.echo("Setup    Reuse the prepared checkout. No new setup commands.")
    for label, commands in (
        ("Setup", () if reuse else config.project.setup),
        ("Checks", config.checks.code),
    ):
        if commands:
            typer.echo(f"{label:9}{literal(' · '.join(commands))}")
    if not config.checks.code:
        typer.echo("Checks   No code checks configured")
    implementation = recipe.implementation_review
    how = (
        "with implementation review" if implementation and implementation.reviewer else "separately"
    )
    docs = (f"Assess changes before publishing ({how})", *config.checks.docs)
    typer.echo(f"Docs     {literal(' · '.join(docs))}")
    typer.echo(f"Before push    {literal(_review(recipe.implementation_review))}")
    typer.echo(f"On ready PR    {literal(_review(recipe.pr_review))}")


def run_task(
    task_id: str,
    *,
    base: str | None,
    recipe: str | None,
    use_brief: bool,
    as_json: bool,
    preview_only: bool,
    edit: bool = False,
    adopted: Offer | None = None,
) -> None:
    from wade.services import approval, delivery_preview, task_status
    from wade.services.delivery import coordination, flow
    from wade.ui import prompts

    try:
        result = (
            adopted.task
            if adopted and adopted.task
            else preview(Path.cwd(), task_id, base=base, recipe=recipe, use_brief=use_brief)
        )
        if adopted:
            result = existing_work(result)
        if as_json and edit:
            raise typer.BadParameter("Use --edit in an interactive preview without --json.")
        if as_json:
            typer.echo(result.model_dump_json(context="preview"))
            return
        display_preview(result)
        selected: tuple[StatusAction, ...] = task_status.automatic(result)
        request_review = False
        if edit:
            if not approval.can_confirm() or not prompts.is_tty():
                raise ValueError("Edit the preview in a separate interactive terminal.")
            names = delivery_preview.choices(result)
            recipe = names[prompts.select("Recipe for this run", list(names))]
            result = preview(Path.cwd(), task_id, base=base, recipe=recipe, use_brief=use_brief)
            if (
                result.recipe.planning == "new"
                and "plan_review" not in result.target.config.project.required_reviews
            ):
                use_brief = prompts.confirm("Use the brief as-is and skip planning?")
                if use_brief:
                    result = preview(Path.cwd(), task_id, base=base, recipe=recipe, use_brief=True)
            if adopted:
                result = existing_work(result)
            actions, warnings = task_status.options(result)
            for warning in warnings:
                typer.echo(literal(warning))
            options = [literal(task_status.describe(result, a)) for a in actions]
            reviewers = coordination.recipients(result.recipe.pr_review)
            if reviewers:
                options.append(literal(f"Request {reviewers} when ready"))
            if options:
                defaults = task_status.automatic(result)
                checked = tuple(i for i, item in enumerate(actions) if item in defaults)
                title = "Include optional actions in launch approval"
                picks = (
                    prompts.multi_select(title, options, checked)
                    if checked
                    else prompts.multi_select(title, options)
                )
                selected = tuple(actions[i] for i in picks if i < len(actions))
                request_review = len(actions) in picks
            display_preview(result)
            if request_review:
                typer.echo("Included   Request " + literal(reviewers) + " when ready")
        else:
            typer.echo(
                "Use --edit to change this recipe or include review requests and tracker updates."
            )
        for action in selected:
            typer.echo("Included   " + literal(task_status.describe(result, action)))
        if preview_only:
            typer.echo("Preview only. No writer, check or review started.")
            return
        args = ["wade", "adopt" if adopted else "implement"]
        if adopted and adopted.pr:
            args.extend(["--pr", str(adopted.pr)])
        if base:
            args.extend(["--base", base])
        if recipe:
            args.extend(["--recipe", recipe])
        if use_brief:
            args.append("--use-brief")
        if task_id.startswith("-"):
            args.append("--")
        args.append(task_id)
        display_reply(
            flow.start(
                Path.cwd(),
                result,
                continuation=shlex.join(args),
                status_actions=selected,
                adopted=adopted,
                request_review=request_review,
            )
        )
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None


def adopt_cmd(
    task: str | None = typer.Argument(None, help="Task ID. Defaults to the verified local link."),
    pr: int | None = typer.Option(
        None, "--pr", min=1, help="Use an existing open PR in this repository."
    ),
    base: str | None = typer.Option(None, "--base", help="Select a base for a new PR."),
    title: str | None = typer.Option(None, "--title", help="Propose this title for a new task."),
    recipe: str | None = typer.Option(None, "--recipe", help="Override the project's recipe."),
    use_brief: bool = typer.Option(
        False, "--use-brief", help="Use the task as the plan where permitted."
    ),
    edit: bool = typer.Option(False, "--edit", help="Choose a recipe and optional actions."),
    diff: bool = typer.Option(False, "--diff", help="Include the patch in the preview."),
    preview_only: bool = typer.Option(
        False, "--preview", help="Show the offer without starting work."
    ),
    as_json: bool = typer.Option(False, "--json", help="Return a read-only JSON preview."),
) -> None:
    """Verify and deliver work started outside WADE in a separate checkout."""
    from wade.services.delivery import adoption

    try:
        if as_json and edit:
            raise typer.BadParameter("Use --edit without --json.")
        offer = adoption.inspect(
            Path.cwd(),
            task,
            pr=pr,
            base=base,
            title=title,
            recipe=recipe,
            use_brief=use_brief,
            diff=diff,
        )
        if as_json:
            typer.echo(offer.model_dump_json(context="preview"))
            return
        change = offer.changes
        source = change.material.source
        typer.echo(
            literal(
                f"Adopt {source.branch or 'detached work'} at {source.head} "
                f"into {offer.target.base}"
            )
        )
        if offer.pull:
            typer.echo(f"Existing PR #{offer.pull.key.number} · {literal(offer.pull.url)}")
        if change.material.remote_only:
            typer.echo("Use only the published PR. Local edits stay here.")
        else:
            typer.echo(
                "Copy the final working files. Leave the original checkout and staging intact."
            )
        for message in change.commits:
            typer.echo(literal(message))
        for line in change.stat.splitlines():
            typer.echo(literal(line))
        if change.patch:
            for line in change.patch.splitlines():
                typer.echo(literal(line))
        if item := offer.proposed:
            typer.echo(f"Proposed task in {literal(item.destination)}")
            typer.echo(literal(item.title))
            typer.echo(item.body)
            if preview_only:
                return
            created = adoption.create(offer, recipe=recipe, use_brief=use_brief, edit=edit)
            if not created:
                typer.echo("No task created.")
                return
            task = created.task_id
            typer.echo(
                literal(f"Verified task {task}. Use wade adopt with this ID to continue later.")
            )
        elif offer.task:
            task = offer.task.key.task_id
        assert task
        run_task(
            task,
            base=offer.target.base,
            recipe=recipe,
            use_brief=use_brief,
            as_json=False,
            preview_only=preview_only,
            edit=edit,
            adopted=offer,
        )
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
