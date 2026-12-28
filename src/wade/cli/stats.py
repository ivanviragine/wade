"""Read-only summaries for one repository, across linked checkouts."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

import typer

from wade.cli.activity import personal_errors
from wade.cli.daily import Json, Offline
from wade.cli.scopes import Repo
from wade.models.magoo_usage import Activity, ReviewDetails
from wade.models.outcomes import Counts
from wade.services import outcomes, receipts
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


def _money(value: Decimal | None) -> str:
    return "unknown" if value is None else f"${value:.4f}"


def _activity(name: str, row: Activity) -> None:
    price = row.metrics["reported_cost_usd"]
    n = row.calls if row.calls is not None else "?"
    metrics = [f"{_money(price.amount)} · {price.reported}/{n} priced"]
    seconds = row.metrics.get("duration_seconds")
    if seconds:
        timed = f"{seconds.reported}/{n} timed"
        metrics.append(f"{seconds.amount:.1f}s ({timed})" if seconds.amount is not None else timed)
    metrics.extend(
        [
            f"{row.unsuccessful} unsuccessful",
            f"{row.refused} refused",
            f"{row.uncertain if row.uncertain is not None else '?'} uncertain",
        ]
    )
    typer.echo(literal(f"      {name} · " + " · ".join(metrics)))


def _magoo(info: ReviewDetails) -> None:
    typer.echo(f"    Magoo review {info.run} · revision {info.revision}")
    for phase, activity in info.phases.items():
        _activity(phase, activity)
    if (preview := info.preview) and preview.seconds is not None:
        text = f"Historical median · {preview.seconds:.1f}s across {preview.samples} reviews"
        if preview.usd is not None:
            text += f" · {_money(preview.usd)} across {preview.cost_samples} priced reviews"
        typer.echo("      " + text)
    if impact := info.impact:
        typer.echo(
            f"      {impact.claims} claims · {impact.confirmed_claims} confirmed · "
            f"{impact.dropped_claims} dropped · {impact.withheld} findings withheld"
        )
        for label, counts in (("Findings", impact.findings), ("Rechecked", impact.rechecked)):
            if counts:
                typer.echo(
                    "      " + label + " · " + " · ".join(f"{v} {k}" for k, v in counts.items())
                )
    if (later := info.follow_up) and (later.calls != 0 or later.refused):
        _activity(f"Discussion at revision {later.revision} (excluded)", later)


def stats_cmd(
    repo: Repo = None,
    offline: Offline = False,
    as_json: Json = False,
    by_task: bool = False,
    by_pr: bool = False,
    refresh_magoo: Annotated[
        bool,
        typer.Option(
            "--refresh-magoo",
            help="Read local Magoo discussion snapshots for --by-task or --by-pr.",
        ),
    ] = False,
) -> None:
    """Compare recipes, tools and reviewers on similar work in this repository."""
    with personal_errors():
        if by_task and by_pr:
            raise typer.BadParameter("Choose --by-task or --by-pr. The views overlap.")
        if refresh_magoo and (offline or not (by_task or by_pr)):
            raise typer.BadParameter(
                "Use --refresh-magoo with --by-task or --by-pr and without --offline."
            )
        report = outcomes.collect(repo, offline=offline, refresh_magoo=refresh_magoo)
        if by_task or by_pr:
            projection = receipts.project(report, "task" if by_task else "pr")
            if as_json:
                typer.echo(projection.model_dump_json())
                return
            typer.echo(
                f"Reported USD · {_money(projection.reported_usd)} · "
                f"{projection.as_of:%Y-%m-%d %H:%M UTC}"
            )
            for group in projection.groups:
                name = (
                    f"{group.task.provider} · {group.task.scope} · {group.task.task_id}"
                    if group.task
                    else f"{group.pr.repository}#{group.pr.number}"
                    if group.pr
                    else group.bucket
                )
                typer.echo(
                    literal(
                        f"{name} · {_money(group.reported_usd)} · "
                        f"{group.direct_priced}/{group.direct} direct priced"
                        f" · {group.panels} panels ({group.incomplete_panels} incomplete)"
                    )
                )
                typer.echo(
                    f"  Direct {_money(group.direct_usd)} · Panels {_money(group.panel_usd)}"
                    f" · Unsuccessful {_money(group.unsuccessful_usd)}"
                    f" · Retries {_money(group.retry_usd)}"
                )
                for line in group.lines:
                    calls = line.panel_calls if line.panel_calls is not None else "?"
                    typer.echo(
                        literal(
                            f"  {line.stage} · {line.actor} · {line.outcome}"
                            f" · {_money(line.reported_usd)}"
                            + (" · " + line.basis if line.basis else "")
                            + (
                                f" · {line.panel_priced}/{calls} priced"
                                if line.panel_priced is not None
                                else ""
                            )
                            + (" · " + line.reason if line.reason else "")
                            + (
                                f" · separate session {_money(line.session_usd)}"
                                if line.session_usd is not None
                                else ""
                            )
                        )
                    )
                    if line.magoo:
                        _magoo(line.magoo)
            for cohort in projection.deliveries:
                typer.echo(
                    literal(
                        f"Delivered {cohort.day} UTC · {cohort.kind} · {cohort.complexity} · "
                        f"{cohort.recipe}@{cohort.revision} · {', '.join(cohort.actors)}"
                        f" · {cohort.basis}"
                        f" · n={cohort.samples} · median {_money(cohort.median_usd)}"
                        f" / {cohort.median_seconds:.1f}s"
                        f" · p90 {_money(cohort.p90_usd)} / {cohort.p90_seconds:.1f}s"
                        f" · {cohort.retries} retries · {cohort.reworked} reworked"
                    )
                )
            if projection.excluded:
                typer.echo(
                    "Excluded from delivery comparisons · "
                    + ", ".join(
                        f"{n} {k.replace('_', ' ')}" for k, n in projection.excluded.items()
                    )
                )
            for gap in report.gaps:
                typer.echo(literal(gap))
            return
        if as_json:
            typer.echo(
                report.model_dump_json(
                    exclude={
                        "attempts": {"__all__": {"usage": {"details"}, "sessions": {"summary"}}}
                    }
                )
            )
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
