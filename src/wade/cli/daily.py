"""Personal CLI views and explicit local task links."""

from __future__ import annotations

from datetime import date
from html import escape
from pathlib import Path
from typing import Annotated, Literal

import typer

from wade.cli.activity import personal_errors
from wade.cli.scopes import Project, Repo, chosen
from wade.models.availability import Interval, Quota
from wade.models.daily import Action, Coverage, Standup
from wade.models.repo_groups import Scope
from wade.services import (
    availability,
    daily,
    daily_sources,
    daily_views,
    personal,
    reminders,
    task_status,
    time_planning,
)
from wade.ui.console import literal

Offline = Annotated[bool, typer.Option("--offline", help="Use local and cached evidence only.")]
Json = Annotated[bool, typer.Option("--json", help="Output structured evidence.")]


def start_cmd(
    task_id: str = typer.Argument(..., help="Exact tracker ID."), as_json: Json = False
) -> None:
    """Start a task here without switching branches or launching a writer."""
    with personal_errors():
        work = task_status.start(Path.cwd(), task_id)
        if as_json:
            typer.echo(work.model_dump_json())
            return
        assert work.task
        typer.echo(
            literal(f"Working here on {daily_views.subject(work)} · {work.task.current_status}")
        )
        if work.status_result:
            typer.echo(literal(work.status_result))
        if work.uncertain:
            typer.echo("Check the task and branch with wade status.")
        elif work.task.blocked is not False:
            typer.echo("Check blockers and prerequisites before proceeding.")
        elif work.suggestion:
            typer.echo(literal(f"Suggested status · {work.suggestion} · {work.command}"))


def reminders_cmd(
    action: Annotated[
        reminders.Action, typer.Argument(help="Show or control reminders here.")
    ] = "show",
    duration: str | None = typer.Argument(None, help="For snooze, e.g. 2h, 1d or tomorrow."),
    branch: bool = typer.Option(False, "--branch", help="Snooze all reasons on this branch."),
) -> None:
    """Explain or silence reminders while keeping activity and standup evidence."""
    with personal_errors():
        typer.echo(literal(reminders.control(Path.cwd(), action, duration, branch=branch)))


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
        if personal.registry().projects:
            return ["No repositories in this view. See wade project list."]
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


def status_cmd(
    repo: Repo = None,
    project: Project = None,
    offline: Offline = False,
    as_json: Json = False,
) -> None:
    """Refresh worktrees, checkpoints, tasks, PRs and review evidence."""
    with personal_errors():
        data = daily.collect(chosen(repo, project), offline=offline)
        if as_json:
            typer.echo(data.model_dump_json())
            return
        for item in data.work:
            title = f"{', '.join(item.projects)} · {daily_views.subject(item)}"
            if item.task:
                title += f" · {item.task.current_status}"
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
                    if delivery.question_action:
                        typer.echo(literal(f"  {delivery.question_action}"))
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
    if action.estimate_minutes:
        label += f" · {action.estimate_minutes} min"
    if action.command:
        label += "\n      " + literal(action.command)
    for follow_up in action.follow_ups:
        label += "\n      " + literal(f"Follow-up · {follow_up.title} · {follow_up.evidence}")
        label += "\n      " + literal(follow_up.command)
    return label


def today_cmd(
    repo: Repo = None,
    project: Project = None,
    offline: Offline = False,
    as_json: Json = False,
) -> None:
    """Show what needs attention and explain the first choice."""
    with personal_errors():
        data = daily.collect(chosen(repo, project), offline=offline)
        if as_json:
            typer.echo(data.model_dump_json(exclude={"work": daily_views.ended_earlier(data)}))
            return
        if data.coverage and (not data.attention or not data.attention[0].actionable):
            typer.echo("No actionable work found.")
        for index, item in enumerate(data.attention):
            prefix = "Blocked" if not item.actionable else "Next" if index == 0 else "    "
            typer.echo(f"{prefix}  {_attention(item)}")
        _show_coverage(data.coverage)


def _span(slot: Interval) -> str:
    return f"{slot.start:%a %Y-%m-%d %H:%M}-{slot.end:%H:%M}"


def _show_quota(value: Quota) -> None:
    typer.echo(literal(f"Crossby quota · {value.target} · {value.state}"))
    for reading in value.readings:
        reset = f" · resets {reading.resets_at.astimezone():%a %H:%M}" if reading.resets_at else ""
        typer.echo(
            literal(f"  Provider only · {reading.name} · {reading.used_percent:g}% used{reset}")
        )
    for window in value.windows:
        if window.unlimited:
            typer.echo(literal(f"  {window.name} · unlimited"))
            continue
        remaining = (
            f"{window.remaining_requests} requests"
            if window.remaining_requests is not None
            else f"{window.remaining_percent:g}%"
        )
        reset = f" · resets {window.resets_at.astimezone():%a %H:%M}" if window.resets_at else ""
        typer.echo(literal(f"  {window.name} · {remaining} remaining{reset}"))


def next_cmd(
    repo: Repo = None,
    project: Project = None,
    offline: Offline = False,
    as_json: Json = False,
    minutes: int | None = typer.Option(
        None, "--minutes", min=1, help="Only tasks estimated to fit."
    ),
    hours: str | None = typer.Option(
        None, "--hours", help="Use free calendar time within HH:MM-HH:MM."
    ),
    free: bool = typer.Option(
        False, "--free", help="Fit today's current or next Google Calendar focus block."
    ),
    quota: str | None = typer.Option(
        None, "--quota", help="Check TOOL/MODEL via Crossby without launching a model."
    ),
) -> None:
    """Explain the first actionable choice from today without starting work."""
    with personal_errors():
        data = daily.collect(chosen(repo, project), offline=offline)
        free = free or hours is not None
        if project is not None:
            # An account can depend on the repository, so never check it for another one than these.
            repo = next((row.project for row in data.coverage), None)
            quota = quota if repo else None
        choice = time_planning.next_action(
            data,
            repo=repo,
            hours=hours if hours is not None else availability.DEFAULT_HOURS,
            minutes=minutes,
            free=free,
            target=quota,
            offline=offline,
        )
        if as_json:
            typer.echo(choice.model_dump_json())
            return
        if choice.availability:
            if choice.availability.gap:
                typer.echo(choice.availability.gap)
                if minutes:
                    typer.echo(f"Using your {minutes} min budget.")
            elif choice.availability.blocks:
                typer.echo("Focus  " + _span(choice.availability.blocks[0]))
            else:
                typer.echo("No free block left today.")
        if choice.action:
            typer.echo(f"Next  {_attention(choice.action)}")
        elif data.attention and choice.blocked == len(data.attention):
            typer.echo("All known work is blocked. Run wade today for details.")
        elif choice.minutes:
            typer.echo(f"No estimated task fits {choice.minutes} min.")
        elif not free and data.coverage:
            typer.echo("No actionable work found.")
        if free or minutes is not None:
            if choice.unverified_prerequisites:
                typer.echo(f"Unverified prerequisites · {choice.unverified_prerequisites}")
            typer.echo(f"{choice.unknown_estimates} unknown estimates · {choice.blocked} blocked")
        if choice.quota:
            _show_quota(choice.quota)
        _show_coverage(data.coverage)


Day = Annotated[
    str | None, typer.Option("--date", help="First local date, YYYY-MM-DD. Defaults to today.")
]
Hours = Annotated[str, typer.Option("--hours", help="Local working hours, HH:MM-HH:MM.")]


def day_plan_cmd(
    repo: Repo = None,
    project: Project = None,
    day: Day = None,
    hours: Hours = availability.DEFAULT_HOURS,
    offline: Offline = False,
    as_json: Json = False,
) -> None:
    """Suggest work for one day using free/busy availability."""
    _plan(False, chosen(repo, project), day, hours, offline, as_json)


def week_plan_cmd(
    repo: Repo = None,
    project: Project = None,
    day: Day = None,
    hours: Hours = availability.DEFAULT_HOURS,
    offline: Offline = False,
    as_json: Json = False,
) -> None:
    """Fit work into the weekdays of a seven-day window."""
    _plan(True, chosen(repo, project), day, hours, offline, as_json)


def _plan(
    week: bool, scope: Scope | None, day: str | None, hours: str, offline: bool, as_json: bool
) -> None:
    with personal_errors():
        start = date.fromisoformat(day) if day else date.today()
        report = time_planning.plan(
            daily.collect(scope, offline=offline),
            week=week,
            start=start,
            hours=hours,
            offline=offline,
        )
        if as_json:
            typer.echo(report.model_dump_json())
            return
        period = f"{start} - {report.end}" if week else str(start)
        typer.echo(f"Suggestions · {period} · local time")
        if report.availability.gap:
            typer.echo(report.availability.gap)
        else:
            typer.echo(f"Google Calendar · {report.available_minutes} min free")
            for block in report.availability.blocks:
                typer.echo("  " + _span(block))
        typer.echo(f"Estimated work · {report.requested_minutes} min")
        if report.overcommitted_minutes:
            typer.echo(f"Overcommitted by {report.overcommitted_minutes} min")
        for entry in report.scheduled:
            typer.echo(f"{_span(entry.slot)}  {_attention(entry.action)}")
        if report.remaining:
            typer.echo("Unscheduled")
            for item in report.remaining:
                typer.echo(f"  {item.reason} · {_attention(item.action)}")
        _show_coverage(report.coverage)


calendar_app = typer.Typer(
    no_args_is_help=True, help="Use read-only Google Calendar availability for time suggestions."
)


@calendar_app.command("connect")
def calendar_connect(
    credentials: Annotated[
        Path, typer.Option("--credentials", help="Downloaded Google Desktop app JSON.")
    ],
) -> None:
    """Connect the primary calendar on this machine. Request free/busy only."""
    with personal_errors():

        def present(url: str | None) -> None:
            if not url:
                return
            typer.echo(
                "Open this link on this machine to allow free/busy reads for your primary calendar."
            )
            typer.echo(url)

        availability.connect_file(credentials, present)
        typer.echo("Google Calendar connected. Test availability with wade day-plan.")


@calendar_app.command("status")
def calendar_status() -> None:
    """Show whether a local connection is saved without contacting Google."""
    with personal_errors():
        typer.echo(
            "Google Calendar · "
            + ("connection saved" if availability.connected() else "disconnected")
        )


@calendar_app.command("disconnect")
def calendar_disconnect() -> None:
    """Remove the saved connection on this machine."""
    with personal_errors():
        if availability.disconnect():
            typer.echo("Disconnected locally. Revoke the grant separately in your Google Account.")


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
    project: Project = None,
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
        view = daily.collect(chosen(repo, project), day=report_day, offline=offline)
        report = daily_views.standup(view, tuple(plan or ()))
        if as_json or style == "json":
            typer.echo(report.model_dump_json())
        else:
            _report(report, style)
