"""One command surface for the daily workflow and recipe-driven delivery."""

from __future__ import annotations

import sys
from pathlib import Path

import typer

import wade
from wade.cli.activity import activity_app, import_app, repo_app
from wade.cli.admin import admin_app
from wade.cli.ask import ask_cmd, config_ask, config_usage_alerts
from wade.cli.board import board_app
from wade.cli.cockpit import ui_cmd
from wade.cli.continuity import park_cmd, resume_cmd
from wade.cli.daily import (
    calendar_app,
    day_plan_cmd,
    link_cmd,
    next_cmd,
    reminders_cmd,
    standup_cmd,
    start_cmd,
    status_cmd,
    today_cmd,
    unlink_cmd,
    week_plan_cmd,
)
from wade.cli.delivery import adopt_cmd, run_task, submit_cmd
from wade.cli.feedback import feedback_cmd
from wade.cli.jobs import jobs_app
from wade.cli.knowledge import knowledge_app
from wade.cli.planning import plan_v2
from wade.cli.preferences import config_app
from wade.cli.project import project_app
from wade.cli.published import merge_cmd, review_pr_cmd
from wade.cli.scope_check import scope_check_cmd
from wade.cli.skills import skills_app
from wade.cli.stats import stats_cmd
from wade.cli.task import task_app
from wade.cli.worktree import cd, worktree_app
from wade.config.loader import ConfigError
from wade.logging import setup

app = typer.Typer(
    name="wade",
    help="See today's work, plan changes and deliver reviewed pull requests.",
    epilog="Use wade 42 as shorthand for wade implement 42.",
    invoke_without_command=True,
)
review_app = typer.Typer(
    help="Inspect and request reviews on a pull request.", no_args_is_help=True
)


def cli_main() -> None:
    args = sys.argv[1:]
    for index, argument in enumerate(args):
        if argument in ("-v", "--verbose"):
            continue
        if argument.isdigit():
            args.insert(index, "implement")
        break
    try:
        app(args=args)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise SystemExit(1) from None


def version_callback(value: bool) -> None:
    if value:
        typer.echo(f"wade {wade.__version__}")
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Print version and exit.",
        callback=version_callback,
        is_eager=True,
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Enable verbose output.",
    ),
) -> None:
    setup.configure(verbose=verbose)
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


@app.command("plan", rich_help_panel="Workflow")
def plan_cmd(
    brief: str | None = typer.Argument(None, help="Brief for a new plan."),
    base: str | None = typer.Option(None, "--base", help="Base branch for planned work."),
    recipe: str | None = typer.Option(None, "--recipe", help="Choose a planning recipe."),
    discuss: list[str] | None = typer.Option(  # noqa: B008
        None, "--discuss", help="Compare options in Comitia before planning. Repeat per option."
    ),
    files: list[Path] | None = typer.Option(  # noqa: B008
        None, "--from", help="PLAN.md or PLAN-<slug>.md. Repeat for a bundle."
    ),
    resume: str | None = typer.Option(None, "--resume", help="Continue a saved plan by ID."),
    publish: bool = typer.Option(False, "--publish", help="Confirm the reviewed task bundle once."),
    drafts: bool = typer.Option(
        False, "--drafts", help="Publish with empty draft PRs. No review requests."
    ),
    limit: int | None = typer.Option(
        None,
        "--publish-up-to",
        min=1,
        max=50,
        help="Include a bounded task publication in launch approval.",
    ),
    estimates: list[str] | None = typer.Option(  # noqa: B008
        None,
        "--estimate",
        help="Reassess a corrected plan estimate, e.g. PLAN.md=easy. Repeat per member.",
    ),
    preview: bool = typer.Option(False, "--preview", help="Inspect without starting a planner."),
    as_json: bool = typer.Option(False, "--json", help="Inspect the proposed or saved plan."),
    issue: str | None = typer.Option(None, "--issue", "-i", help="Plan an existing issue by ID."),
) -> None:
    """Review a plan for a new brief or an existing task."""
    plan_v2(
        brief or "",
        issue=issue,
        base=base,
        recipe=recipe,
        files=files or [],
        options=tuple(discuss or []),
        resume=resume,
        publish=publish or drafts or limit is not None,
        drafts=drafts,
        limit=limit,
        estimates=estimates or [],
        preview=preview,
        as_json=as_json,
    )


@app.command("implement", rich_help_panel="Workflow")
def implement_cmd(
    target: str = typer.Argument(..., help="Task ID, for example 42 or PAY-142."),
    base: str | None = typer.Option(None, "--base", help="Target branch for this delivery."),
    preview: bool = typer.Option(
        False, "--preview", help="Inspect the delivery plan without launching."
    ),
    recipe: str | None = typer.Option(
        None, "--recipe", help="Override the project's recipe selection."
    ),
    use_brief: bool = typer.Option(
        False, "--use-brief", help="Use a precise brief without new planning."
    ),
    edit: bool = typer.Option(False, "--edit", help="Edit this run's recipe and optional actions."),
    as_json: bool = typer.Option(False, "--json", help="Show the resolved preview as JSON."),
) -> None:
    """Preview or start delivery of one task."""
    run_task(
        target,
        base=base,
        recipe=recipe,
        use_brief=use_brief,
        as_json=as_json,
        preview_only=preview,
        edit=edit,
    )


app.add_typer(
    task_app,
    name="task",
    rich_help_panel="Task Management",
)
app.add_typer(board_app, name="board", rich_help_panel="Task Management")
app.add_typer(repo_app, name="repo", rich_help_panel="Daily work")
app.add_typer(project_app, name="project", rich_help_panel="Daily work")
app.add_typer(activity_app, name="activity", rich_help_panel="Daily work")
app.add_typer(import_app, name="import", rich_help_panel="Daily work")
app.command("i", hidden=True)(implement_cmd)
app.command("p", hidden=True)(plan_cmd)
app.command("submit", hidden=True)(submit_cmd)
app.command("feedback", rich_help_panel="Daily work")(feedback_cmd)
app.command("merge", rich_help_panel="Workflow")(merge_cmd)
review_app.command("pr")(review_pr_cmd)
app.command("park", rich_help_panel="Daily work")(park_cmd)
app.command("resume", rich_help_panel="Daily work")(resume_cmd)
app.command("scope-check", rich_help_panel="Daily work")(scope_check_cmd)
app.command("adopt", rich_help_panel="Workflow")(adopt_cmd)
app.command("start", rich_help_panel="Daily work")(start_cmd)
app.command("reminders", rich_help_panel="Daily work")(reminders_cmd)
app.command("link", rich_help_panel="Daily work")(link_cmd)
app.command("unlink", rich_help_panel="Daily work")(unlink_cmd)
app.command("status", rich_help_panel="Daily work")(status_cmd)
app.command("today", rich_help_panel="Daily work")(today_cmd)
app.command("stats", rich_help_panel="Daily work")(stats_cmd)
app.command("ui", rich_help_panel="Daily work")(ui_cmd)
app.add_typer(jobs_app, name="jobs", rich_help_panel="Daily work")
app.command("next", rich_help_panel="Daily work")(next_cmd)
app.command("ask", rich_help_panel="Daily work")(ask_cmd)
app.command("oracle", hidden=True)(ask_cmd)  # The earlier name.
app.command("day-plan", rich_help_panel="Daily work")(day_plan_cmd)
app.command("week-plan", rich_help_panel="Daily work")(week_plan_cmd)
app.add_typer(calendar_app, name="calendar", rich_help_panel="Daily work")
app.command("standup", rich_help_panel="Daily work")(standup_cmd)
app.add_typer(
    worktree_app,
    name="worktree",
    rich_help_panel="Worktree Management",
)


app.command("cd", rich_help_panel="Worktree Management")(cd)
app.add_typer(review_app, name="review", rich_help_panel="Workflow")
app.add_typer(knowledge_app, name="knowledge", rich_help_panel="Knowledge")
app.add_typer(skills_app, name="skills", rich_help_panel="Setup")
config_app.command("ask")(config_ask)
config_app.command("oracle", hidden=True)(config_ask)
config_app.command("usage-alerts")(config_usage_alerts)
app.add_typer(config_app, name="config", rich_help_panel="Setup")
for command in admin_app.registered_commands:
    command.rich_help_panel = "Setup"
    app.registered_commands.append(command)
