"""Personal setup and local evidence commands."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated

import typer

from wade.models.activity import PersonalChange, PersonalSkills
from wade.models.config import ProviderID
from wade.services import activity, personal_skills, registration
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
        typer.echo("Personal setup · applies to all linked worktrees of each registered checkout.")
        for project in change.after.projects:
            mode = "hooks on" if change.after.enabled and project.hooks else "hooks off"
            typer.echo(literal(f"  {project.alias} · {project.root} · {mode}"))
            if project.exclude.paths:
                typer.echo(literal("  Excluding " + ", ".join(project.exclude.paths)))
            try:
                provider = tracker(project) if project.root.is_dir() else project.provider
            except registration.PERSONAL_ERRORS:
                typer.echo("  Daily provider unavailable. Check .wade.yml.")
                provider = None
            if provider:
                scope = " ".join(f"{k}={v}" for k, v in provider.settings.items())
                ref = provider.api_token_env or ""
                typer.echo(literal(f"  Daily reads · {provider.name} {scope} {ref}".rstrip()))
            if project.exclude.tasks or project.exclude.lists:
                typer.echo(
                    literal(
                        f"  Exclude tasks {project.exclude.tasks} · lists {project.exclude.lists}"
                    )
                )
        if change.skill_targets is not None:
            requested = {s.directory for s in change.skill_targets}
            for old in change.before.skills:
                if old.directory not in requested:
                    typer.echo(literal(f"Remove unchanged WADE skills from {old.directory}"))
        if change.skill_targets:
            typer.echo("Personal WADE skill · status, today, next and standup across projects.")
            for target in change.skill_targets:
                typer.echo(literal(f"  {target.host} · {target.directory}"))
            typer.echo("Works with hooks off. The tool sees requested task and PR details.")
        if change.refresh_hosts and change.after.installed:
            typer.echo("Tools send local events to WADE. Only registered work is recorded.")
            typer.echo(
                "~/.wade/personal stores times, Git identity, paths, task and PR metadata. "
                "No file contents or commands."
            )
            for item in change.after.installed:
                typer.echo(literal(f"  {item.host} · {item.file}"))
            typer.echo(
                "Reload your tools and check host permissions. Use wade activity off to stop."
            )
    notices = registration.apply(change, command=command, confirm=confirm)
    for notice in notices:
        typer.echo("Coverage · " + literal(notice), err=True)


@repo_app.command("add")
def add(
    path: Annotated[Path, typer.Argument(help="Any checkout in the repository.")] = Path("."),
    alias: str | None = typer.Option(None, "--as", help="Short personal name."),
    hooks: bool | None = typer.Option(
        None, "--hooks/--no-hooks", help="Enable or disable activity hooks for this repository."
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
    """Preview and register this repository. Hooks are enabled by default."""
    with personal_errors():
        change = registration.add(
            path,
            alias=alias,
            hooks=hooks,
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
    repo: str | None = typer.Option(None, "--repo", help="One registered alias."),
    days: int = typer.Option(7, "--days", min=1, help="Days of local commit history."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Preview missing commits without importing."
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Import missing commits attributed to your Git email. Works with hooks off."""
    with personal_errors():
        result = activity.sync(alias=repo, days=days, dry_run=dry_run)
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
