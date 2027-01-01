"""Personal setup and local evidence commands."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated

import typer

from wade.cli.prerequisites import Accounts, CheckJSON, CheckOnly, show_checks
from wade.cli.scopes import Project, Repo, chosen
from wade.config.loader import ConfigError
from wade.models.activity import PersonalChange, PersonalSkills
from wade.models.config import ProviderID
from wade.models.job import Fact
from wade.services import (
    activity,
    jobs,
    new_repositories,
    personal_skills,
    registration,
    repo_groups,
)
from wade.services.personal import registry, tracker
from wade.ui.console import literal

repo_app = typer.Typer(
    help="Register local repositories and their linked worktrees.", no_args_is_help=True
)
activity_app = typer.Typer(help="Control offline activity collection.", no_args_is_help=True)
import_app = typer.Typer(help="Bring in selected personal history once.", no_args_is_help=True)


@contextmanager
def personal_errors() -> Iterator[None]:
    """Present a local workflow error consistently across personal commands."""
    try:
        yield
    except registration.PERSONAL_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None


def apply_registration(
    change: PersonalChange, command: list[str], *, confirm: bool = False
) -> None:
    if confirm:
        for line in registration.describe(change):
            typer.echo(literal(line))
    notices = registration.apply(change, command=command, confirm=confirm)
    for notice in notices:
        typer.echo("Coverage · " + literal(notice), err=True)


@repo_app.command("add")
def add(
    path: Annotated[Path, typer.Argument(help="Any checkout in the repository.")] = Path("."),
    alias: str | None = typer.Option(None, "--as", help="Short personal name."),
    check_only: CheckOnly = False,
    accounts: Accounts = False,
    as_json: CheckJSON = False,
    hooks: bool | None = typer.Option(
        None, "--hooks/--no-hooks", help="Enable or disable activity hooks for this repository."
    ),
    chat_tasks: bool | None = typer.Option(
        None,
        "--chat-tasks/--no-chat-tasks",
        hidden=True,  # Retain existing command lines. This flag no longer gates creation.
    ),
    use_project_tracker: bool = typer.Option(
        False, "--use-project-tracker", help="Clear the personal tracker override."
    ),
    exclude: Annotated[
        list[str] | None,
        typer.Option("--exclude", help="Relative path or glob to omit. Repeat to add more."),
    ] = None,
    provider: Annotated[
        ProviderID | None, typer.Option("--provider", help="Personal task connection.")
    ] = None,
    team_id: str | None = typer.Option(None, "--team-id", help="ClickUp workspace ID."),
    list_id: str | None = typer.Option(None, "--list-id", help="ClickUp list ID."),
    token_env: str | None = typer.Option(
        None, "--token-env", help="Name of the ClickUp token variable."
    ),
    tasks_file: str | None = typer.Option(None, "--tasks-file", help="Markdown tasks file."),
    exclude_task: Annotated[
        list[str] | None, typer.Option("--exclude-task", help="Exact task ID. Repeatable.")
    ] = None,
    exclude_list: Annotated[
        list[str] | None, typer.Option("--exclude-list", help="ClickUp list ID. Repeatable.")
    ] = None,
) -> None:
    """Review personal setup. Hooks are enabled by default."""
    show_checks(path, check_only=check_only, accounts=accounts, as_json=as_json)
    with personal_errors():
        change = registration.add(
            path,
            alias=alias,
            hooks=hooks,
            chat_tasks=chat_tasks,
            use_project_tracker=use_project_tracker,
            exclude=tuple(exclude or ()),
            provider=registration.connection(provider, team_id, list_id, token_env, tasks_file),
            exclude_tasks=tuple(exclude_task or ()),
            exclude_lists=tuple(exclude_list or ()),
        )
        project = change.after.projects[-1]
        command = ["repo", "add", str(project.root), "--as", project.alias]
        if hooks is not None:
            command.append("--hooks" if hooks else "--no-hooks")
        if chat_tasks is not None:
            command.append("--chat-tasks" if chat_tasks else "--no-chat-tasks")
        if use_project_tracker:
            command.append("--use-project-tracker")
        for flag, value in (
            ("--provider", provider),
            ("--team-id", team_id),
            ("--list-id", list_id),
            ("--token-env", token_env),
            ("--tasks-file", tasks_file),
        ):
            if value is not None:
                command.extend([flag, value])
        for flag, values in (
            ("--exclude", exclude),
            ("--exclude-task", exclude_task),
            ("--exclude-list", exclude_list),
        ):
            for pattern in values or []:
                command.extend([flag, pattern])
        apply_registration(change, command, confirm=True)
        if change.skill_targets:
            skills = registry().skills
            if skills:
                _installed_skills(skills)
                typer.echo("Reload your tools to use installed skills.")
        typer.echo(f"Registered {project.alias}. Run wade repo list for coverage.")


@repo_app.command("add-selection", hidden=True)
def add_selection(
    selection: Annotated[str | None, typer.Argument()] = None,
    selection_fd: Annotated[int | None, typer.Option("--selection-fd", hidden=True)] = None,
) -> None:
    """Resume the exact repository selection copied from the cockpit."""

    def show(facts: tuple[Fact, ...]) -> None:
        for fact in facts:
            for line in f"{fact.label} · {fact.value}".split("\n"):
                typer.echo(literal(line))

    with personal_errors():
        try:
            result = new_repositories.continue_in_terminal(
                selection, show, selection_fd=selection_fd
            )
            for line in result.split("\n"):
                typer.echo(literal(line))
        except (ConfigError, jobs.DeclinedError) as exc:
            typer.echo(literal(str(exc)), err=True)
            raise typer.Exit(1) from None


def _installed_skills(skills: tuple[PersonalSkills, ...]) -> None:
    for skill in skills:
        typer.echo(literal(f"{skill.host} · {personal_skills.shortcuts(skill)}"))


@repo_app.command("list")
def list_repos(as_json: bool = typer.Option(False, "--json")) -> None:
    """Show local aliases, covered checkouts and installed hosts."""
    with personal_errors():
        state = registry()
        if as_json:
            typer.echo(state.model_dump_json())
            return
        hosts = ", ".join(i.host for i in state.installed)
        _installed_skills(state.skills)
        if not state.projects:
            typer.echo("No registrations. Run wade repo add PATH.")
        for project in state.projects:
            active = state.enabled and project.hooks
            mode = (hosts or "hooks unavailable") if active else "hooks off"
            if not project.root.is_dir():
                mode = "checkout unavailable"
            else:
                try:
                    provider = tracker(project)
                    mode += f" · {provider.name if provider else 'local only'}"
                except registration.PERSONAL_ERRORS:
                    mode += " · provider unavailable"
            typer.echo(literal(f"{project.alias} · {project.root} + linked worktrees · {mode}"))


@repo_app.command("remove")
def remove(alias: str = typer.Argument(...)) -> None:
    """Stop observation and retain the original history and work."""
    with personal_errors():
        apply_registration(registration.remove(alias), ["repo", "remove", alias])
        typer.echo(f"Removed {alias}. Local history preserved.")


@activity_app.command("off")
def off(repo: str | None = typer.Option(None, "--repo")) -> None:
    """Disable hook collection everywhere or for one alias."""
    with personal_errors():
        apply_registration(registration.toggle(False, repo), ["activity", "off"])
        typer.echo("Hooks off for " + (repo or "all repositories") + ".")


@activity_app.command("on")
def on(repo: str | None = typer.Option(None, "--repo")) -> None:
    """Enable the global switch or opt a repository back in."""
    with personal_errors():
        command = ["activity", "on"] + (["--repo", repo] if repo is not None else [])
        apply_registration(registration.toggle(True, repo), command, confirm=True)
        typer.echo("Updated collection. Run wade repo list for coverage.")


@activity_app.command("sync")
def sync(
    repo: Repo = None,
    project: Project = None,
    days: int = typer.Option(7, "--days", min=1, help="Days of local commit history."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Preview missing commits without importing."
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Import missing commits attributed to your Git email. Works with hooks off."""
    with personal_errors():
        covered = repo_groups.covered(chosen(repo, project))
        result = activity.sync(covered, days=days, dry_run=dry_run)
        if as_json:
            typer.echo(result.model_dump_json())
            return
        for item in result.events:
            place = item.location
            typer.echo(
                literal(
                    f"{item.at.date()} · {place.path} · {(place.head or '')[:10]} · "
                    f"{len(item.paths)} paths" + (" (partial)" if item.partial else "")
                )
            )
        for message in result.notices:
            typer.echo("Coverage · " + literal(message), err=True)
        verb = "Would import" if dry_run else "Imported"
        typer.echo(f"{verb} {len(result.events)} local commits.")


@import_app.command("dale")
def import_dale(
    repo: Annotated[
        list[str] | None,
        typer.Option("--repo", help="Registered alias. Repeat to select several. Defaults to all."),
    ] = None,
    start: str | None = typer.Option(
        None,
        "--from",
        help="First local date, YYYY-MM-DD. Defaults to 30 days including the end date.",
    ),
    end: str | None = typer.Option(
        None, "--to", help="Last local date, YYYY-MM-DD. Defaults to today."
    ),
    source: Annotated[
        Path | None, typer.Option("--source", help="DALE folder. Defaults to ~/.dale.")
    ] = None,
    apply: bool = typer.Option(False, "--apply", help="Confirm and import the preview locally."),
    as_json: bool = typer.Option(
        False, "--json", help="Show every eligible record without writing."
    ),
) -> None:
    """Preview DALE history, parked work and supported preferences. No tracker writes."""
    from wade.services import dale_import

    if apply and as_json:
        raise typer.BadParameter("Use --apply without --json to confirm the preview.")
    folder = (source or Path.home() / ".dale").expanduser().resolve()
    with personal_errors():
        until = date.fromisoformat(end) if end else date.today()
        since = date.fromisoformat(start) if start else until - timedelta(days=29)
        view = dale_import.inspect(folder, tuple(repo or ()), since, until)
        if as_json:
            typer.echo(view.model_dump_json())
            return
        typer.echo(literal(f"DALE · {folder} · {since} to {until} · {', '.join(view.projects)}"))
        typer.echo(f"{len(view.events)} observations · {len(view.checkpoints)} handoffs")
        for row in view.events[:12]:
            assert row.dale
            ref = row.location.branch or (row.location.head or "")[:10]
            detail = ", ".join(row.paths[:2]) if row.paths else f"PR #{row.pr}" if row.pr else ""
            typer.echo(
                literal(
                    f"  {row.at.astimezone():%Y-%m-%d %H:%M} · {ref} · {row.dale.kind} {detail}"
                )
            )
        if len(view.events) > 12:
            typer.echo("  See --json for all observations.")
        for saved in view.checkpoints:
            place = saved.snapshot.checkout
            typer.echo(literal(f"  {place.path} · {place.branch} · {saved.next_action}"))
        if view.standup_format:
            typer.echo(f"Standup format · {view.standup_format}")
        for message, count in view.notices.items():
            typer.echo(literal(f"{message} ({count})"))
        if not view.changes:
            typer.echo("No new records or settings to import.")
        elif not apply:
            typer.echo("Preview only. Use --apply to confirm this selection.")
        elif dale_import.apply(folder, view):
            typer.echo("Imported into your local WADE profile. DALE files are unchanged.")
        else:
            typer.echo("Import declined.")
