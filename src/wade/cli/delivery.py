"""Terminal rendering for project setup and delivery."""

from __future__ import annotations

import shlex
from contextlib import nullcontext
from pathlib import Path
from typing import Annotated

import typer

from wade.models.launch import LaunchChoice
from wade.models.recipe import Preview
from wade.models.run import Reply
from wade.services.delivery import summary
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


def display_preview(result: Preview, *, reuse: bool = False, draft: bool = False) -> None:
    for fact in summary.facts(result, reuse=reuse, draft=draft):
        label = fact.label.ljust(9) if len(fact.label) < 9 else fact.label + "   "
        first, *rest = fact.value.split("\n")
        typer.echo("\n".join([label + first, *(" " * 9 + line for line in rest)]))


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
    from wade.services import approval, delivery_preview, launch_options, task_status
    from wade.services.delivery import flow
    from wade.ui import prompts

    try:
        external = bool(adopted and adopted.target.external)
        result = (
            adopted.task
            if adopted and adopted.task
            else preview(
                Path.cwd(),
                task_id,
                base=base,
                external=external,
                recipe=recipe,
                use_brief=use_brief,
            )
        )
        if adopted:
            result = existing_work(result)
        if as_json and edit:
            raise typer.BadParameter("Use --edit in an interactive preview without --json.")
        if as_json:
            typer.echo(result.model_dump_json(context="preview"))
            return
        display_preview(result)
        offer = launch_options.offered(result.target, result.recipe)
        choice = LaunchChoice()
        if edit:
            if not approval.can_confirm() or not prompts.is_tty():
                raise ValueError("Edit the preview in a separate interactive terminal.")
            names = delivery_preview.choices(result)
            recipe = names[prompts.select("Recipe for this run", list(names))]
            result = preview(
                Path.cwd(),
                task_id,
                base=base,
                external=external,
                recipe=recipe,
                use_brief=use_brief,
            )
            offer = launch_options.offered(result.target, result.recipe)
            if result.recipe.planning == "new" and offer.may_skip_plan:
                use_brief = prompts.confirm("Use the brief as-is and skip planning?")
                if use_brief:
                    result = preview(
                        Path.cwd(),
                        task_id,
                        base=base,
                        external=external,
                        recipe=recipe,
                        use_brief=True,
                    )
            if adopted:
                result = existing_work(result)
            for warning in offer.warnings:
                typer.echo(literal(warning))
            options = [literal(task_status.describe(result, move)) for move in offer.moves]
            if offer.reviewers:
                options.append(literal(f"Request {offer.reviewers} when ready"))
            picks: list[int] = []
            if options:
                checked = tuple(i for i, m in enumerate(offer.moves) if m in offer.automatic)
                title = "Include optional actions in launch approval"
                picks = prompts.multi_select(title, options, checked)
            choice = LaunchChoice(
                moves=tuple(move for i, move in enumerate(offer.moves) if i in picks),
                reviewers=offer.reviewers if len(offer.moves) in picks else "",
            )
            display_preview(result)
        else:
            typer.echo(
                "Use --edit to change this recipe or include review requests and tracker updates."
            )
        moves = launch_options.accept(offer, choice)
        for fact in launch_options.included(result, moves, choice.reviewers):
            typer.echo("Included   " + fact.value)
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
                status_actions=moves,
                adopted=adopted,
                request_review=bool(choice.reviewers),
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
        with nullcontext() if preview_only else adoption.reserve_pull(offer):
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
