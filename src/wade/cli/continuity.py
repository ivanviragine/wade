"""Thin terminal and JSON views of a local handoff."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import typer

from wade.models.continuity import Checkpoint, Snapshot
from wade.services import continuity
from wade.services.project_setup import SETUP_ERRORS
from wade.ui.console import literal as _literal


def _error(exc: Exception) -> None:
    typer.echo("\n".join(_literal(line) for line in str(exc).split("\n")), err=True)


def _describe(saved: Checkpoint) -> None:
    checkout = saved.snapshot.checkout
    ref = checkout.branch or "detached HEAD"
    task = saved.links.task
    pr = saved.links.pr
    typer.echo(f"Parked  {_literal(ref)}  ·  {(checkout.head or 'unborn')[:10]}")
    typer.echo(f"Folder  {_literal(str(checkout.path))}")
    if task:
        typer.echo(f"Task    {task.provider}  {_literal(task.task_id)}  ({_literal(task.scope)})")
    if pr:
        typer.echo(f"PR      {_literal(pr.repository)}#{pr.number}")
    if saved.imported_from:
        typer.echo("Source  DALE handoff")
    if saved.last_check:
        typer.echo(f"Check   {_literal(saved.last_check)} (at park)")
    if saved.next_action:
        label = "Suggested" if saved.automatic_step else "Next"
        typer.echo(f"{label:<7} {_literal(saved.next_action)}")


def _changes(state: Snapshot) -> None:
    count = len(state.changes) + state.omitted_paths
    if not count:
        typer.echo("Working tree clean")
        return
    typer.echo(f"{count} changed path{'s' if count != 1 else ''}  ·  index / working tree")
    for item in state.changes[:10]:
        old = f"{_literal(item.original_path)} → " if item.original_path else ""
        typer.echo(f"  {_literal(item.status)}  {old}{_literal(item.path)}")
    if len(state.changes) > 10:
        typer.echo(f"  … {len(state.changes) - 10} more listed in --json.")
    if state.omitted_paths:
        typer.echo(f"  {state.omitted_paths} paths omitted from the checkpoint.")


def park_cmd(
    next_action: str | None = typer.Option(None, "--next", help="What to do when you return."),
    question: str | None = typer.Option(
        None, "--question", help="Save a scope question for this writer locally."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the saved checkpoint as JSON."),
) -> None:
    """Save a local checkpoint without touching staged or unstaged work."""
    from wade.services.delivery import flow

    try:
        saved = flow.park(Path.cwd(), next_action=next_action, question=question)
    except SETUP_ERRORS as exc:
        _error(exc)
        raise typer.Exit(1) from None
    if as_json:
        typer.echo(saved.model_dump_json())
        return
    _describe(saved)
    _changes(saved.snapshot)
    if question:
        typer.echo(
            "Question saved locally. Answer with wade resume or use "
            "wade resume --ask LOGIN for a linked GitHub issue."
        )
        return
    typer.echo("Return with wade resume.")


def resume_cmd(
    task_id: str | None = typer.Argument(None, help="Exact task ID linked to the checkpoint."),
    pr: int | None = typer.Option(None, "--pr", min=1, help="Linked pull request number."),
    repo: str | None = typer.Option(None, "--repo", help="Registered alias or checkout path."),
    branch: str | None = typer.Option(None, "--branch", help="Saved branch or detached commit."),
    answer: str | None = typer.Option(None, "--answer", help="Answer the parked question locally."),
    question_id: str | None = typer.Option(
        None, "--question-id", help="Match a saved question tag."
    ),
    ask: str | None = typer.Option(
        None, "--ask", metavar="LOGIN", help="Preview a parked question for one GitHub user."
    ),
    work: str | None = typer.Option(
        None, "--work", help="Add work to this PR, or say how to fix its CI."
    ),
    update: bool = typer.Option(
        False, "--update", help="Merge the latest base into this PR and recheck it."
    ),
    fix_ci: bool = typer.Option(
        False, "--fix-ci", help="Give the writer this PR's failed checks and their logs."
    ),
    offline: bool = typer.Option(
        False,
        "--offline",
        help="Inspect local state without refreshing GitHub or continuing a run.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Print saved and current facts as JSON."),
) -> None:
    """Continue a managed session or find local work after parking."""
    from wade.cli.delivery import display_preview, display_reply
    from wade.services.delivery import ci, controller, coordination, flow, plan_drafts, records

    if question_id is not None and answer is None:
        raise typer.BadParameter("Use --question-id with --answer.", param_hint="--question-id")
    if answer is not None and (as_json or ask is not None or work is not None or update or fix_ci):
        raise typer.BadParameter("Use --answer with the parked task or PR.", param_hint="--answer")
    if offline and (ask is not None or work is not None or update or fix_ci):
        raise typer.BadParameter(
            "Use --offline without --ask, --work, --update or --fix-ci.", param_hint="--offline"
        )
    if ask is not None and (as_json or work is not None):
        raise typer.BadParameter("Use --ask without --json or --work.", param_hint="--ask")
    if work is not None and (not pr or as_json):
        raise typer.BadParameter("Use --work with --pr in a terminal.", param_hint="--work")
    if update and (not pr or as_json or work is not None or ask is not None):
        raise typer.BadParameter(
            "Use --update with only --pr in a terminal.", param_hint="--update"
        )
    if fix_ci and (not pr or as_json or ask is not None or update):
        raise typer.BadParameter(
            "Use --fix-ci with --pr in a terminal. Only --work can add to it.",
            param_hint="--fix-ci",
        )
    if repo == "":
        raise typer.BadParameter("Specify a checkout path.", param_hint="--repo")
    try:
        path, exact = continuity.resume_target(repo)
        run, current = (
            controller.select_for_resume(
                path,
                task_id=task_id,
                pr=pr,
                branch=branch,
                exact_checkout=exact,
                offline=offline,
            )
            if path.is_dir()
            else (None, None)
        )
        if answer is not None:
            from wade.services.delivery import questions

            if not run:
                raise continuity.ContinuityError("No managed writer with a parked question here.")
            questions.answer_locally(run, answer, question_id)
            typer.echo("Answer saved locally.")
        if run:
            budget = records.saved_budget(run)
            if as_json:
                snapshot = run.model_dump(
                    mode="json",
                    include={
                        "id": True,
                        "phase": True,
                        "checkout": True,
                        "branch": True,
                        "head": True,
                        "pr": True,
                        "next_action": True,
                        "reply": True,
                        "repairs": True,
                        "comparison": True,
                        "scope_question": {"text": True, "tag": True, "post": {"login", "url"}},
                        "test_first": {"command", "paths", "expected_failure", "observed"},
                        "publication": {"delivered", "covers_task"},
                        "preview": {"key": True, "recipe": True, "target": {"base"}},
                    },
                )
                notices: list[str] = []
                checkpoint = continuity.managed_checkpoint(run, notices=notices)
                snapshot["notices"] = notices
                snapshot["checkpoint"] = (
                    {
                        **checkpoint.model_dump(
                            mode="json", include={"saved_at", "next_action", "automatic_step"}
                        ),
                        "head": checkpoint.snapshot.checkout.head,
                    }
                    if checkpoint
                    else None
                )
                snapshot["writer_active"] = records.alive(run.writer)
                snapshot["controller_active"] = records.controller_alive(run)
                snapshot["pr_review"] = (
                    budget.model_dump(mode="json", exclude={"reports", "attempts"})
                    if budget
                    else None
                )
                typer.echo(json.dumps(snapshot))
                return
            typer.echo(f"{_literal(run.branch)} · {_literal(str(run.checkout))} · {run.phase}")
            if budget and budget.limit:
                typer.echo(
                    f"PR #{budget.pr.number} · {budget.limit - len(budget.heads)} of "
                    f"{budget.limit} PR review rounds left"
                )
            if offline:
                return
            if work is not None or update or fix_ci:
                args = ["wade", "resume", "--pr", str(pr)]
                args.extend(["--fix-ci"] if fix_ci else ["--update"] if update else [])
                args.extend(["--work", work] if work is not None else [])
                if repo:
                    args.extend(["--repo", repo])
                if work is not None:
                    typer.echo("Work    " + _literal(work))
                failed = None
                if fix_ci:
                    if not run.pr:
                        raise continuity.ContinuityError("No published PR for this delivery.")
                    failed = ci.to_fix(coordination.lookup(run.root, run.pr.number)[0])
                    typer.echo("Failed checks\n" + ci.named(failed))
                display_reply(
                    flow.continue_pr(
                        run,
                        ci.instructions(failed, work) if failed else work,
                        shlex.join(args),
                        current=current,
                        repairs=failed.head if failed else None,
                        show=lambda result: display_preview(result, reuse=True),
                    )
                )
            else:
                display_reply(flow.resume(run, ask=ask, current=current))
            return
        if ask is not None:
            raise continuity.ContinuityError("No managed writer with a parked question here.")
        if work is not None or update or fix_ci:
            raise continuity.ContinuityError("No managed delivery found for this PR.")
        try:
            result = continuity.resume(
                path, task_id=task_id, pr=pr, branch=branch, exact_checkout=exact
            )
        except continuity.NoCheckpointError:
            if offline and pr:
                raise continuity.ContinuityError(
                    "No local run or parked checkout for this PR. Retry without --offline "
                    "to check planning drafts and GitHub."
                ) from None
            found = (
                plan_drafts.lookup(path, pr, branch, exact=exact) if pr and path.is_dir() else None
            )
            if found:
                draft, task, root = found
                command = shlex.join(["wade", "implement", "--", task.task_id])
                if as_json:
                    typer.echo(
                        json.dumps(
                            {
                                "phase": "planned",
                                "pr": draft.pr.model_dump(),
                                "task": task.model_dump(),
                                "branch": draft.branch,
                                "base": draft.base,
                                "root": str(root),
                                "next_action": command,
                            }
                        )
                    )
                else:
                    typer.echo(
                        _literal(
                            f"Planning draft #{pr} → {draft.base}. Start in {root} with {command}"
                        )
                    )
                return
            from wade.services import daily

            if not pr:
                raise
            discovered = daily.discover_pr(path, pr, branch, exact=exact)
            if discovered is None:
                raise
            result = discovered
    except SETUP_ERRORS as exc:
        _error(exc)
        raise typer.Exit(1) from None
    if as_json:
        typer.echo(result.model_dump_json())
        return
    _describe(result.checkpoint)
    for message in result.notices:
        typer.echo(_literal(message))
    if result.current is None:
        typer.echo("At the time of parking")
        _changes(result.checkpoint.snapshot)
        return
    saved = result.checkpoint.snapshot
    if saved.omitted_paths or continuity.changes_differ(result.checkpoint, result.current):
        typer.echo("When parked")
        _changes(saved)
        typer.echo("Now")
    _changes(result.current)
    folder = result.current.checkout.path
    if not Path.cwd().resolve().is_relative_to(folder) and str(folder).isprintable():
        typer.echo(f"Open    cd -- {shlex.quote(str(folder))}")
