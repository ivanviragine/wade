"""Personal CLI views and explicit local task links."""

from __future__ import annotations

from datetime import date
from html import escape
from pathlib import Path
from typing import Annotated, Literal

import typer

from wade.cli.activity import personal_errors
from wade.models.daily import Action, Coverage, NextAction, Standup
from wade.services import daily, daily_sources, daily_views, personal
from wade.ui.console import literal

Repo = Annotated[
    str | None, typer.Option("--repo", help="One registered alias or . for this repo.")
]
Offline = Annotated[bool, typer.Option("--offline", help="Use local and cached evidence only.")]
Json = Annotated[bool, typer.Option("--json", help="Output structured evidence.")]


def link_cmd(
    task_id: str = typer.Argument(..., help="Exact tracker ID."), as_json: Json = False
) -> None:
    """Verify a task and group this branch with it locally."""
    with personal_errors():
        result = daily_sources.link(Path.cwd(), task_id)
        if as_json:
            typer.echo(result.model_dump_json())
        elif result.task:
            task = result.task
            name = daily_views.task_name(task)
            typer.echo(literal(f"Linked {result.checkout.branch} to {name} · {task.title}"))
            typer.echo("Local only. Run wade status to inspect the link.")


def unlink_cmd() -> None:
    """Remove the current branch's local task link, keeping any verified PR."""
    with personal_errors():
        result = daily_sources.link(Path.cwd(), None)
        typer.echo(literal(f"No local task link on {result.checkout.branch}."))


def _coverage(sources: tuple[Coverage, ...]) -> list[str]:
    if not sources:
        return ["No registrations. Run wade repo add PATH."]
    lines = []
    for item in sources:
        label = f"{item.project} · {item.source} {item.state}"
        if item.at:
            label += item.at.astimezone().strftime(" at %Y-%m-%d %H:%M")
        if item.gaps:
            label += " · " + ", ".join(item.gaps)
        lines.append(literal(label))
    return lines


def _show_coverage(sources: tuple[Coverage, ...]) -> None:
    typer.echo("Coverage")
    for text in _coverage(sources):
        typer.echo(f"  {text}")


def status_cmd(repo: Repo = None, offline: Offline = False, as_json: Json = False) -> None:
    """Refresh worktrees, checkpoints, tasks, PRs and review evidence."""
    with personal_errors():
        data = daily.collect(repo, offline=offline)
        if as_json:
            typer.echo(data.model_dump_json())
            return
        for item in data.work:
            title = f"{', '.join(item.projects)} · {daily_views.subject(item)}"
            if item.task:
                title += f" · {item.task.status}"
                if item.task.blocked is None:
                    title += " · prerequisites unknown"
                elif item.task.blocked:
                    title += " · blocked"
            if item.uncertain:
                title += " · verify link"
            if item.commits:
                title += f" · {len(item.commits)} local commits"
                if imported := sum(e.dale is not None for e in item.commits):
                    title += f" ({imported} via DALE)"
            typer.echo(literal(title))
            for row in item.local:
                branch = row.location.branch or (row.location.head or "")[:9]
                state = (
                    f"{len(row.snapshot.changes)} changed paths" if row.snapshot else "historical"
                )
                typer.echo(literal(f"  {row.project} · {row.location.path} · {branch} · {state}"))
                if history := daily_views.history_text(row):
                    typer.echo(literal("  DALE · " + history))
                if row.delivery:
                    delivery = row.delivery
                    checked = (
                        "no checks yet"
                        if delivery.passed is None
                        else ("last check passed" if delivery.passed else "last check failed")
                    )
                    typer.echo(
                        literal(
                            f"  {delivery.recipe} · {delivery.phase} → {delivery.base} · {checked}"
                        )
                    )
                    if delivery.review_limit:
                        typer.echo(
                            f"  PR review rounds · {delivery.rounds}/{delivery.review_limit}"
                        )
                if row.checkpoint:
                    check = row.checkpoint.last_check or "no check recorded"
                    note = row.checkpoint.next_action or "wade resume"
                    typer.echo(literal(f"  Parked · {note} · {check}"))
            for p in item.pulls:
                threads = p.open_threads if p.open_threads is not None else "unknown"
                typer.echo(
                    literal(
                        f"  {p.url} · {p.state} → {p.base} · CI {p.checks or 'unknown'}"
                        f" · {threads} open threads · {p.decision or 'no decision'}"
                    )
                )
            for note in daily_views.local_feedback(item):
                typer.echo(literal("  " + note))
            if item.waiting_for:
                typer.echo(literal("  Waiting for review from " + ", ".join(item.waiting_for)))
            for follow_up in item.follow_ups:
                typer.echo(literal(f"  Follow-up · {follow_up.title} · {follow_up.evidence}"))
                typer.echo(literal(f"    {follow_up.command}"))
            if item.suggestion:
                typer.echo(literal(f"  Suggested status · {item.suggestion} · {item.command}"))
        _show_coverage(data.coverage)


def _attention(action: Action) -> str:
    label = literal(f"{', '.join(action.projects)} · {action.subject} · {action.reason}")
    if action.command:
        label += "\n      " + literal(action.command)
    for follow_up in action.follow_ups:
        label += "\n      " + literal(f"Follow-up · {follow_up.title} · {follow_up.evidence}")
        label += "\n      " + literal(follow_up.command)
    return label


def today_cmd(repo: Repo = None, offline: Offline = False, as_json: Json = False) -> None:
    """Show what needs attention and explain the first choice."""
    with personal_errors():
        data = daily.collect(repo, offline=offline)
        if as_json:
            typer.echo(data.model_dump_json())
            return
        if not data.attention or not data.attention[0].actionable:
            typer.echo("No actionable work found.")
        for index, item in enumerate(data.attention):
            prefix = "Blocked" if not item.actionable else "Next" if index == 0 else "    "
            typer.echo(f"{prefix}  {_attention(item)}")
        _show_coverage(data.coverage)


def next_cmd(repo: Repo = None, offline: Offline = False, as_json: Json = False) -> None:
    """Explain the first actionable choice from today without starting work."""
    with personal_errors():
        data = daily.collect(repo, offline=offline)
        first = next((x for x in data.attention if x.actionable), None)
        if as_json:
            typer.echo(NextAction(action=first, coverage=data.coverage).model_dump_json())
            return
        if first:
            typer.echo(f"Next  {_attention(first)}")
        elif data.attention:
            typer.echo("All known work is blocked. Run wade today for details.")
        else:
            typer.echo("No actionable work found.")
        _show_coverage(data.coverage)


def _report(report: Standup, style: str) -> None:
    heading = {"markdown": "## ", "plain": "", "slack": "*"}[style]

    def safe(s: str) -> str:
        return escape(literal(s), quote=False) if style == "slack" else literal(s)

    def section(title: str) -> None:
        typer.echo(heading + title + ("*" if style == "slack" else ""))

    section(f"Observed · {report.date}")
    if not report.observed:
        typer.echo("- No activity verified for this date.")
    for row in report.observed:
        refs = []
        for source in row.evidence:
            if source in row.text:
                continue
            if "/commit/" in source and any("/pull/" in ref for ref in row.evidence):
                continue
            if source.startswith("https://") and style == "markdown":
                refs.append(f"<{safe(source)}>")
            else:
                refs.append(safe(source))
        suffix = " · " + " · ".join(refs) if refs else ""
        typer.echo("- " + safe(row.text) + suffix)
    if report.plans:
        section("Planned")
        for plan in report.plans:
            typer.echo("- " + safe(plan))
    section("Coverage")
    for line in _coverage(report.coverage):
        typer.echo("- " + safe(line))


def standup_cmd(
    repo: Repo = None,
    offline: Offline = False,
    as_json: Json = False,
    plan: Annotated[
        list[str] | None, typer.Option("--plan", help="An explicit plan. Repeat to add more.")
    ] = None,
    day: str | None = typer.Option(
        None, "--date", help="Local date in YYYY-MM-DD. Defaults to today."
    ),
    style: Annotated[
        Literal["plain", "markdown", "slack", "json"] | None, typer.Option("--format")
    ] = None,
) -> None:
    """Prepare an evidence-backed update. Nothing is posted."""
    try:
        report_day = date.fromisoformat(day) if day else date.today()
    except ValueError:
        raise typer.BadParameter("Use YYYY-MM-DD.", param_hint="--date") from None
    with personal_errors():
        style = style or personal.registry().standup_format or "plain"
        view = daily.collect(repo, day=report_day, offline=offline)
        report = daily_views.standup(view, tuple(plan or ()))
        if as_json or style == "json":
            typer.echo(report.model_dump_json())
        else:
            _report(report, style)
