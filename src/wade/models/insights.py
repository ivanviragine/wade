"""Scoped, read-only evidence for cost questions."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from wade.models.recipe import Settings
from wade.models.review_panel import Signals


class Estimate(BaseModel):
    attempt_id: str
    app: str
    workflow: str
    started_at: AwareDatetime
    tool: str
    model: str | None
    estimated_usd: Decimal = Field(ge=0, le=1_000_000, allow_inf_nan=False)
    cost_source: Literal["calculated"] = "calculated"
    price_source: Literal["manual", "public", "history", "api", "manual_api"] | None = None
    method: Literal[
        "plan_calls", "plan_seconds", "plan_tokens", "quota_points", "peer_median", "api_tokens"
    ]
    samples: int = Field(strict=True, gt=0)


class Snapshot(BaseModel):
    version: Literal[1]
    generated_at: AwareDatetime
    estimates: tuple[Estimate, ...]
    estimation_skipped_records: int = Field(strict=True, ge=0)


class SourcedCosts(Settings):
    """Subtotals by origin, already included in reported or estimated USD."""

    cost_sources: dict[str, Decimal] = Field(default_factory=dict)


class Coverage(Settings):
    attempts: int
    counts: dict[str, int]
    percentages: dict[str, float | None]
    confidence: dict[str, int]


class Driver(SourcedCosts):
    stage: str
    actor: str
    provider: str | None
    models: tuple[str, ...]
    basis: str | None
    attempts: int
    priced: int
    reported_usd: Decimal | None
    estimated_usd: Decimal | None


class ReviewRound(Settings):
    stage: str
    actor: str
    reported_usd: Decimal | None
    partial: bool
    outcomes: Signals | None
    claims: int | None
    confirmed: int | None
    dropped: int | None


class WorkCost(SourcedCosts):
    coverage: Coverage
    identifier: str | None = Field(exclude=True)
    name: str
    title: str | None
    category: str
    complexity: str | None
    recipes: tuple[str, ...]
    runs: int
    delivered: int
    merged: int
    unknown_outcomes: int
    reworked: int
    reported_usd: Decimal | None
    estimated_usd: Decimal | None
    methods: dict[str, int]
    unknown_direct: int
    incomplete_panels: int
    review_usd: Decimal | None
    implementation_usd: Decimal | None
    retries: int
    retry_usd: Decimal | None
    unsuccessful: int
    unsuccessful_usd: Decimal | None
    unselected_usd: Decimal | None
    drivers: tuple[Driver, ...]
    panels: tuple[ReviewRound, ...]


class Forecast(Settings):
    category: str
    complexity: str
    recipe: str
    revision: str
    actors: tuple[str, ...]
    basis: str
    samples: int
    median_usd: Decimal
    p90_usd: Decimal
    median_seconds: float
    reworked: int
    merged_unchanged: int
    unknown_outcomes: int
    retries: int
    median_gap_usd: Decimal | None = None


class OwnerUsage(SourcedCosts):
    coverage: Coverage
    app: str
    tool: str
    calls: int
    unsuccessful: int
    reported_usd: Decimal | None
    priced: int
    estimated_usd: Decimal | None
    estimated: int
    methods: dict[str, int]
    models: dict[str, int]
    failed_usd: Decimal | None


class Breakdown(SourcedCosts):
    coverage: Coverage
    groups: int
    assigned: int
    reported_usd: Decimal | None
    estimated_usd: Decimal | None
    unknown_direct: int
    incomplete_panels: int
    review_usd: Decimal | None
    implementation_usd: Decimal | None
    retries: int
    retry_usd: Decimal | None
    unsuccessful: int
    unsuccessful_usd: Decimal | None
    unselected_usd: Decimal | None
    reworked: int
    deliveries: int
    bases: dict[str, int]


class Insights(SourcedCosts):
    coverage: Coverage
    breakdown: Breakdown
    by_category: dict[str, Breakdown]
    owner_usage: tuple[OwnerUsage, ...]
    dimension: Literal["task", "pr"]
    as_of: AwareDatetime
    snapshot_at: AwareDatetime | None
    reported_usd: Decimal | None
    estimated_usd: Decimal | None
    methods: dict[str, int]
    unknown_direct: int
    incomplete_panels: int
    work: tuple[WorkCost, ...]
    forecasts: tuple[Forecast, ...]
    excluded: dict[str, int]
    gaps: tuple[str, ...]
