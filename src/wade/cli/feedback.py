"""Inspect and select feedback, with one terminal decision for the correction run."""

from __future__ import annotations

import json
import shlex

import typer

from wade.cli.delivery import display_preview, display_reply
from wade.models.run import FeedbackItem
from wade.services import approval, continuity
from wade.services.delivery import coordination, feedback, flow
from wade.services.project_setup import SETUP_ERRORS
from wade.ui import prompts
from wade.ui.console import literal


def _label(item: FeedbackItem) -> str:
    where = ", ".join(item.paths) or "PR"
    flag = (
        " · resolved, check conversation"
        if item.resolved
        else " · outdated"
        if item.outdated
        else ""
    )
    return literal(f"{item.source} · {where}{flag} · {item.url or item.id}")


def _choice(item: FeedbackItem) -> str:
    # Keep the same readable identity in both menus, even after narrowing the list.
    return literal(" ".join(item.text.split())[:80]) + " · " + _label(item)


def feedback_cmd(
    pr: int | None = typer.Option(None, "--pr", min=1, help="PR number. Defaults to this branch."),
    repo: str | None = typer.Option(None, "--repo", help="Registered alias or checkout path."),
    recipe: str | None = typer.Option(None, "--recipe", help="Override the correction recipe."),
    edit: bool = typer.Option(
        False, "--edit", help="Choose findings and which threads may be resolved."
    ),
    preview: bool = typer.Option(False, "--preview", help="Inspect only."),
    as_json: bool = typer.Option(
        False, "--json", help="Inspect feedback without starting a writer."
    ),
) -> None:
    """Check feedback and correct the existing PR without renewing its review allowance."""
    try:
        path, _ = continuity.resume_target(repo)
        targets = feedback.targets(path, pr)
        if not targets:
            typer.echo('{"items":[]}' if as_json else "No open PR for this branch.")
            return
        index = 0
        if len(targets) > 1:
            if as_json:
                typer.echo(json.dumps({"choices": [p.url for p in targets]}))
                return
            if not prompts.is_tty():
                raise ValueError("Several open PRs. Select one with --pr NUMBER.")
            index = prompts.select("Choose a PR", [literal(f"{p.url} → {p.base}") for p in targets])
        inbox = feedback.inspect(path, targets[index])
        if as_json:
            typer.echo(inbox.model_dump_json())
            return
        heading = f"{inbox.url} → {inbox.base} · {inbox.head[:10]}"
        if inbox.limit:
            noun = "round" if inbox.remaining == 1 else "rounds"
            heading += f" · PR review · {inbox.remaining} {noun} left"
        typer.echo(literal(heading))
        for previous in inbox.previous:
            typer.echo("Previous  " + literal(previous))
        items = inbox.items
        for i, item in enumerate(items, 1):
            typer.echo(f"{i}. {_label(item)}")
            for line in item.text.splitlines():
                typer.echo("    " + literal(line))
        target = ["--pr", str(inbox.key.number), "--repo", repo or str(path.resolve())]
        if inbox.active:
            if inbox.saved:
                target[-1] = str(inbox.saved.checkout)
            typer.echo(
                "Existing run. Continue with " + literal(shlex.join(["wade", "resume", *target]))
            )
            return
        if not items:
            typer.echo("No outstanding feedback on this PR.")
            return
        if not inbox.saved:
            typer.echo(
                "No managed checkout for this PR. Adopt the work before starting corrections."
            )
            return
        typer.echo("Correction recipe    " + literal(recipe or inbox.saved.preview.recipe.name))
        if preview:
            return
        if recipe:
            target.extend(["--recipe", recipe])
        command = shlex.join(["wade", "feedback", *target, *(["--edit"] if edit else [])])
        if not approval.can_confirm() or (edit and not prompts.is_tty()):
            typer.echo("Continue in a separate terminal with " + literal(command))
            return
        if edit:
            indexes = prompts.multi_select("Investigate", [_choice(item) for item in items])
            items = tuple(items[i] for i in indexes)
            if not items:
                typer.echo("No changes selected.")
                return
        candidates = [t for t in items if t.can_resolve and not t.resolved]
        if edit and candidates:
            pick = prompts.multi_select(
                "May resolve after a verified fix", [_choice(t) for t in candidates]
            )
            candidates = [candidates[n] for n in pick]
        selected = feedback.choose(inbox, items, tuple(t.id for t in candidates))
        typer.echo("Selected corrections for this run")
        for i, item in enumerate(selected.items, 1):
            typer.echo(f"{i}. {_choice(item)}")
        request_review = False
        names = coordination.recipients(inbox.saved.preview.recipe.pr_review)
        if names and not inbox.draft and inbox.remaining:
            typer.echo(literal(f"After a push · {names}."))
            if edit:
                request_review = prompts.confirm("Include this review request in launch approval?")
        typer.echo("Use --edit to change the selection.")
        display_reply(
            flow.continue_pr(
                inbox.saved,
                feedback.instructions(selected),
                command,
                show=lambda request: display_preview(request, reuse=True, draft=inbox.draft),
                selection=selected,
                reviewed=inbox.head,
                request_review=request_review,
                recipe=recipe,
            )
        )
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
