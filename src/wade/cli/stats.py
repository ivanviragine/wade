"""Read-only summaries for one repository, across linked checkouts."""

from __future__ import annotations

import typer

from wade.cli.activity import personal_errors
from wade.cli.daily import Json, Offline
from wade.cli.scopes import Repo
from wade.models.outcomes import Counts
from wade.services import outcomes
from wade.ui.console import literal


def _metrics(row: Counts) -> str:
    cost = "unknown cost" if row.reported_usd is None else f"${row.reported_usd:.4f} reported"
    prices = f" ({row.missing_cost}/{row.attempts} missing)" if row.attempts else ""
    if row.partial_panels:
        prices += f" · {row.partial_panels} partial panel totals"
    elapsed = "unknown elapsed"
    if row.median_elapsed_seconds is not None:
        elapsed = f"median {row.median_elapsed_seconds / 60:.1f} min"
    return (
        f"n={row.samples} · {row.delivered} delivered · {row.merged_unchanged} merged unchanged"
        f" · {row.changed} changed · {row.missing_outcome} unknown PR outcomes\n"
        f"    {cost}{prices} · {elapsed}"
        f" ({row.missing_elapsed} missing) · {row.failed_attempts} unsuccessful attempts\n"
        f"    Extra approvals {row.interventions} · Repairs {row.repairs}"
        f" · Revised after review {row.reworked}"
    )


def stats_cmd(repo: Repo = None, offline: Offline = False, as_json: Json = False) -> None:
    """Compare recipes, tools and reviewers on similar work in this repository."""
    with personal_errors():
        report = outcomes.collect(repo, offline=offline)
        if as_json:
            typer.echo(report.model_dump_json())
            return
        if not report.samples:
            typer.echo("No visible recorded runs in this repository.")
            for gap in report.gaps:
                typer.echo(literal(gap))
            return
        typer.echo("All runs · " + _metrics(report.totals))
        for gap in report.gaps:
            typer.echo(literal(gap))
        typer.echo(
            "Each row covers whole runs. Rows can overlap. Use --json for individual results."
        )
        previous = ""
        for row in sorted(
            report.comparisons, key=lambda r: (r.kind, r.complexity or "", r.had_plan)
        ):
            plan = "existing plan" if row.had_plan else "no starting plan"
            label = f"{row.kind} · {row.complexity or 'unknown complexity'} · {plan}"
            if label != previous:
                typer.echo("\n" + literal(label))
                typer.echo(" Runs  Sent  Reviews   USD*    Median*   Approvals  Reworked")
                previous = label
            reviews = str(row.completed_reviews) if row.stage else "-"
            cost = "?" if row.reported_usd is None else f"{row.reported_usd:.4f}"
            seconds = row.median_elapsed_seconds
            duration = "?" if seconds is None else f"{seconds / 60:.1f}m"
            method = row.stage.replace("_", " ") + " · " if row.stage else ""
            name = literal(f"{method}{row.dimension} {row.name}")
            typer.echo(
                f"{row.samples:>5} {row.delivered:>5} {reviews:>8} {cost:>8} "
                f"{duration:>10} {row.interventions:>10} {row.reworked:>9}   {name}"
            )
            missing = []
            if row.missing_cost:
                missing.append(f"cost for {row.missing_cost}/{row.attempts} attempts")
            if row.partial_panels:
                missing.append(f"some prices in {row.partial_panels} panel totals")
            if row.missing_elapsed:
                missing.append(f"elapsed time for {row.missing_elapsed}/{row.samples} runs")
            if missing:
                typer.echo("       * Missing " + " and ".join(missing))
