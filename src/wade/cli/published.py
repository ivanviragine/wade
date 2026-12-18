"""Read review evidence, request a round or approve an exact merge."""

from __future__ import annotations

from typing import Annotated

import typer

from wade.models.published import ReviewStatus
from wade.services import continuity
from wade.services.delivery import coordination, merging
from wade.services.project_setup import SETUP_ERRORS
from wade.ui.console import literal

Pr = Annotated[
    int | None, typer.Option("--pr", min=1, help="PR number. Defaults to this branch's open PR.")
]
Repo = Annotated[str | None, typer.Option("--repo", help="Registered alias or checkout path.")]
Json = Annotated[bool, typer.Option("--json", help="Show a read-only preview as JSON.")]


def _show(status: ReviewStatus) -> None:
    typer.echo(
        literal(
            f"{status.url} · {status.state} · {status.head[:10]} → {status.base} · "
            f"CI {status.checks or 'no checks'} · {status.open_threads} open threads"
        )
    )
    rounds = (
        f"{status.rounds}/{status.limit} WADE review rounds"
        if status.limit
        else "No WADE review rounds recorded"
    )
    typer.echo(literal(f"{rounds} · {status.decision or 'no GitHub decision'}"))
    for review in status.reviews:
        typer.echo(literal(f"  {review.name} · {review.head[:10]} · {review.result}"))
    if status.requested or status.triggered:
        typer.echo(literal("Requested   " + ", ".join((*status.requested, *status.triggered))))
    if status.missing:
        label = (
            "Waiting for current review"
            if status.state in ("open", "draft")
            else "No passing result for this revision"
        )
        typer.echo(literal(label + "   " + ", ".join(status.missing)))
    for note in status.notes:
        typer.echo(literal(note))


def review_pr_cmd(
    pr: Pr = None,
    repo: Repo = None,
    request: bool = typer.Option(False, "--request", help="Confirm outstanding review requests."),
    as_json: Json = False,
) -> None:
    """Inspect published PR reviews. Confirm a request with --request."""
    try:
        path, _ = continuity.resume_target(repo)
        health, run = coordination.lookup(path, pr)
        status = coordination.status(health, run)
        if as_json:
            typer.echo(status.model_dump_json())
            return
        _show(status)
        if request:
            if not run:
                raise ValueError("A confirmed delivery is required to request a review.")
            typer.echo(literal(coordination.request(run, health)))
        elif status.actions or status.magoo_available:
            typer.echo("Include --request to confirm a review.")
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None


def merge_cmd(
    pr: Pr = None,
    repo: Repo = None,
    cleanup: bool = typer.Option(False, "--cleanup", help="Offer local cleanup after merging."),
    preview: bool = typer.Option(False, "--preview", help="Inspect readiness without merging."),
    as_json: Json = False,
) -> None:
    """Verify the delivered PR, then confirm the exact merge into the agreed branch."""
    try:
        path, _ = continuity.resume_target(repo)
        health, run = coordination.lookup(path, pr)
        if not run:
            raise ValueError(coordination.unlinked_message(health.pr))
        offer = merging.preview(run, health)
        if as_json:
            typer.echo(offer.model_dump_json())
            return
        _show(offer.review)
        typer.echo(
            literal(
                f"Target   {offer.review.base} at {offer.base_head[:10]} · "
                f"{offer.method or 'no merge method'} · {offer.reference}"
            )
        )
        for reason in offer.blockers:
            typer.echo(literal("Blocked   " + reason))
        if preview:
            return
        typer.echo(literal(merging.merge(run, health, offer, cleanup=cleanup)))
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
