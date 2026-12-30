"""Task subcommands — create, list, read, update, close, deps."""

from __future__ import annotations

import json
import shlex
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import typer
from pydantic import ValidationError

from wade.cli.scopes import Repo
from wade.models.task import Task, parse_dependency_refs
from wade.models.task_creation import Assignment
from wade.services import project_tasks
from wade.services.project_setup import SETUP_ERRORS
from wade.ui.console import literal

task_app = typer.Typer(
    help="Read and manage tasks on the configured tracker.",
    no_args_is_help=True,
)


@contextmanager
def _tracker(repo: str | None = None) -> Iterator[project_tasks.Project]:
    try:
        with project_tasks.access(Path.cwd(), repo=repo) as source:
            yield source
    except SETUP_ERRORS as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


def _assignment(add: list[str] | None, remove: list[str] | None, clear: bool) -> Assignment:
    def split(values: list[str] | None) -> tuple[str, ...]:
        return tuple(item.strip() for value in values or [] for item in value.split(","))

    if clear and (add or remove):
        raise typer.BadParameter("Use --unassigned separately from individual assignees.")
    try:
        return Assignment(add=split(add), remove=split(remove), clear=clear)
    except ValidationError:
        raise typer.BadParameter("Use me or a positive numeric ClickUp user ID.") from None


def _task_file(raw: str) -> Path:
    try:
        return Path(raw).expanduser()
    except RuntimeError:
        typer.echo(literal(f"Cannot expand path {raw}. Use a full or relative path."), err=True)
        raise typer.Exit(1) from None


def _display(
    source: project_tasks.Project,
    tasks: list[Task],
    *,
    as_json: bool,
    body: bool = False,
    deps: bool = False,
) -> None:
    rows = []
    for t in tasks:
        row: dict[str, object] = {
            "number": t.id,
            "title": t.title,
            "state": t.state.value,
            "labels": [label.name for label in t.labels],
            "url": t.url,
        }
        if body:
            row["body"] = t.body
        refs = parse_dependency_refs(t.body, source.config.provider.name) if deps else {}
        if any(refs.values()):
            row["deps"] = refs
        if as_json:
            rows.append(row)
            continue
        typer.echo(literal(f"{t.id} · {t.state} · {t.title}"))
        if body:
            for line in t.body.splitlines():
                typer.echo(literal(line))
        for kind, numbers in refs.items():
            if numbers:
                typer.echo(literal(f"  {kind.replace('_', ' ')} {', '.join(numbers)}"))
    if as_json:
        typer.echo(json.dumps(rows[0] if body else rows, indent=2))
    elif not tasks:
        typer.echo("No tasks found.")


@task_app.command()
def create(
    assignee: list[str] | None = typer.Option(  # noqa: B008
        None,
        "--assignee",
        "-a",
        help="ClickUp user ID or me (default). Repeat or separate with commas.",
    ),
    unassigned: bool = typer.Option(
        False, "--unassigned", help="Create without ClickUp assignees."
    ),
    title: str | None = typer.Option(None, "--title", "-t", help="New task title."),
    body: str | None = typer.Option(None, "--body", "-b", help="Task description."),
    body_file: str | None = typer.Option(
        None, "--body-file", help="Path to a file whose contents become the issue body."
    ),
    label: list[str] | None = typer.Option(  # noqa: B008
        None, "--label", "-l", help="Extra label(s) to apply (can repeat)."
    ),
    repo: str | None = typer.Option(
        None, "--repo", help="Registered project for a conversational preview or its creation."
    ),
    preview: bool = typer.Option(
        False,
        "--preview",
        help="Prepare a task for chat. Replaces the project's previous preview.",
    ),
    apply: str | None = typer.Option(
        None,
        "--apply",
        metavar="ID",
        help="Repeat the exact draft fields to create a task approved in chat, once.",
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Return the preview or created task as JSON."
    ),
) -> None:
    """Preview a task and confirm its creation on the configured tracker."""
    if repo is not None and not (preview or apply is not None):
        raise typer.BadParameter("Use --repo with --preview or --apply ID.")
    if apply is not None and preview:
        raise typer.BadParameter("Choose --preview or --apply ID.")
    selection = _assignment(assignee, None, unassigned)
    people = () if selection.clear else selection.add or None
    if not title:
        raise typer.BadParameter("Supply --title for the new task.")
    if body_file is not None and body is not None:
        raise typer.BadParameter("Choose --body or --body-file.")
    try:
        content = _task_file(body_file).read_text(encoding="utf-8") if body_file else body or ""
        if preview or apply is not None:
            result = (
                project_tasks.preview_task(
                    repo or ".", title, content, label or [], assignees=people
                )
                if apply is None
                else project_tasks.apply_task(
                    repo or ".", apply, title, content, label or [], assignees=people
                )
            )
        else:
            with _tracker() as source:
                result = project_tasks.create(
                    source, title, content, label or [], body_file=body_file, assignees=people
                )
        if isinstance(result, tuple):
            key, proposed = result
            if json_output:
                typer.echo(
                    json.dumps(
                        {
                            "id": key,
                            "changed": apply is not None,
                            **proposed.model_dump(mode="json"),
                        }
                    )
                )
            else:
                if apply is not None:
                    typer.echo("The task or tracker changed. Review the new draft.")
                target = [proposed.project, proposed.provider, proposed.destination]
                if proposed.list_id:
                    target.append(f"list {proposed.list_id}")
                typer.echo(literal(" · ".join(target)))
                typer.echo(literal(proposed.draft.title))
                if proposed.assignee_ids is not None:
                    typer.echo("Assignees · " + project_tasks.user_list(proposed.assignee_ids))
                if proposed.draft.labels:
                    typer.echo("Labels · " + literal(", ".join(proposed.draft.labels)))
                if proposed.draft.body:
                    typer.echo("\n".join(literal(line) for line in proposed.draft.body.split("\n")))
                typer.echo(f"To create, repeat the draft fields with --apply {key}")
            if apply is not None:
                raise typer.Exit(1)
            return
        created = result
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
    if json_output:
        typer.echo(created.model_dump_json(include={"id", "url", "title"}))
        return
    typer.echo(literal(f"Created {created.id} · {created.title}"))
    if apply is None:
        typer.echo(shlex.join(["wade", "implement", created.id]))


@task_app.command("list")
def list_tasks(
    repo: Repo = None,
    state: str = typer.Option("open", "--state", "-s", help="Filter by state: open, closed, all."),
    limit: int = typer.Option(50, "--limit", min=1, help="Maximum visible tasks."),
    deps: bool = typer.Option(False, "--deps", help="Show dependency refs."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """List tasks on the project tracker or a registered personal tracker."""
    with _tracker(repo) as source:
        _display(source, project_tasks.tasks(source, state, limit), as_json=json_output, deps=deps)


@task_app.command()
def read(
    number: str = typer.Argument(..., help="Task ID to read (e.g. 42 or abc1234)."),
    repo: Repo = None,
    json_output: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Read a task."""
    with _tracker(repo) as source:
        _display(source, [project_tasks.read(source, number)], as_json=json_output, body=True)


@task_app.command("move")
def move_status(
    number: str = typer.Argument(..., help="Exact task ID."),
    status: str = typer.Argument(..., help="An open status on the configured list or board."),
    repo: str = typer.Option(".", "--repo", help="Registered alias or . for this checkout."),
    apply: bool = typer.Option(
        False, "--apply", help="Apply this status without a terminal prompt."
    ),
) -> None:
    """Move an open ClickUp task or GitHub issue card, even without a WADE run."""
    from wade.cli.activity import personal_errors
    from wade.services import task_status

    with personal_errors():
        typer.echo(literal(task_status.move(repo, number, status, apply=apply)))


@task_app.command("sync")
def sync_status(
    number: str = typer.Argument(..., help="Exact task ID."),
    repo: str = typer.Option(".", "--repo", help="Registered alias or . for this checkout."),
    pr: int | None = typer.Option(None, "--pr", min=1, help="Require this PR."),
) -> None:
    """Apply one verified automatic rule. Suggestions stay pending."""
    from wade.cli.activity import personal_errors
    from wade.services import task_status

    with personal_errors():
        typer.echo(literal(task_status.sync(repo, number, pr=pr)))


@task_app.command()
def update(
    assignee: list[str] | None = typer.Option(  # noqa: B008
        None,
        "--assignee",
        "-a",
        help="Add a ClickUp user ID or me. Repeat or separate with commas.",
    ),
    remove_assignee: list[str] | None = typer.Option(  # noqa: B008
        None,
        "--remove-assignee",
        help="Remove a ClickUp user ID or me. Repeat or separate with commas.",
    ),
    unassigned: bool = typer.Option(
        False, "--unassigned", help="Clear all ClickUp user assignments."
    ),
    number: str = typer.Argument(..., help="Task ID to update (e.g. 42 or abc1234)."),
    plan_file: str | None = typer.Option(
        None, "--plan-file", help="Path to markdown file with new body."
    ),
    comment: str | None = typer.Option(None, "--comment", help="Comment text to add."),
    status: str | None = typer.Option(None, "--status", help="Apply a verified status suggestion."),
    pr: int | None = typer.Option(None, "--pr", min=1, help="Require the PR in the status offer."),
    apply: bool = typer.Option(
        False, "--apply", help="Apply this status without a terminal prompt."
    ),
    dismiss: bool = typer.Option(False, "--dismiss", help="Decline this status suggestion."),
    snooze: bool = typer.Option(False, "--snooze", help="Hide this status suggestion for one day."),
    repo: str | None = typer.Option(None, "--repo", help="Registered alias for a status change."),
) -> None:
    """Update a task or apply the suggested move from wade today."""
    if pr is not None and status is None:
        raise typer.BadParameter("Use --pr with a PR-backed --status suggestion.")
    if (snooze or apply or dismiss) and status is None:
        raise typer.BadParameter("Use --apply, --dismiss or --snooze with the suggested --status.")
    if status is not None:
        from wade.cli.activity import personal_errors
        from wade.services import task_status

        if assignee or remove_assignee or unassigned:
            raise typer.BadParameter("Apply --status separately from assignee changes.")
        if plan_file is not None or comment is not None:
            raise typer.BadParameter("Apply --status separately from body edits and comments.")
        with personal_errors():
            message = task_status.update(
                repo or ".",
                number,
                status,
                snooze=snooze,
                apply=apply,
                dismiss=dismiss,
                expected_pr=pr,
            )
            typer.echo(literal(message))
        return
    if repo is not None:
        raise typer.BadParameter("Use --repo with --status.")

    assignment = _assignment(assignee, remove_assignee, unassigned)
    plan_path = _task_file(plan_file) if plan_file else None
    with _tracker() as source:
        project_tasks.update(source, number, plan_path, comment, assignment=assignment)
        typer.echo(literal(f"Updated {number}"))


@task_app.command()
def close(
    number: str = typer.Argument(..., help="Task ID to close (e.g. 42 or abc1234)."),
    repo: str | None = typer.Option(None, "--repo", help="Registered alias for a delivered task."),
    pr: int | None = typer.Option(None, "--pr", min=1, help="Require the PR in the closure offer."),
    apply: bool = typer.Option(
        False, "--apply", help="Apply this closure without a terminal prompt."
    ),
) -> None:
    """Apply a verified completion suggestion for delivered work."""
    from wade.cli.activity import personal_errors
    from wade.services import task_status

    with personal_errors():
        typer.echo(
            literal(task_status.update(repo or ".", number, None, apply=apply, expected_pr=pr))
        )


@task_app.command()
def deps(
    numbers: list[str] = typer.Argument(..., help="Task IDs to check."),  # noqa: B008
    repo: Repo = None,
    json_output: bool = typer.Option(False, "--json", help="Show declared edges as JSON."),
    check: bool = typer.Option(False, "--check", help="Check declared links (the default)."),
) -> None:
    """Check declared dependencies among the selected tasks. This never edits the tracker."""
    with _tracker(repo) as source:
        edges = project_tasks.dependencies(source, numbers)
        if json_output:
            typer.echo(json.dumps([edge.model_dump() for edge in edges]))
            return
        if not edges:
            typer.echo("No declared links.")
        for edge in edges:
            typer.echo(literal(f"{edge.task} depends on {edge.depends_on}"))
