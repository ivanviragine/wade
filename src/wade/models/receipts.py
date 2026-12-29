"""Local cost projections over visible execution records."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, Field

from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.magoo_usage import ReviewDetails
from wade.models.recipe import Settings
from wade.models.review_panel import Signals
from wade.models.task import Complexity


class Line(Settings):
    link: tuple[str, str, str | None] | None = Field(None, exclude=True)
    signals: Signals | None = Field(None, exclude=True)
    stage: str
    actor: str
    outcome: str
    started: AwareDatetime
    target: str | None
    base: str | None
    panel: bool
    reported_usd: Decimal | None
    basis: str | None
    source: str | None
    provider_outcome: str | None
    provider_seconds: float | None
    panel_calls: int | None
    panel_priced: int | None
    magoo: ReviewDetails | None = Field(None, exclude_if=lambda v: v is None)
    tokens: dict[str, int]
    session_tokens: dict[str, int]
    session_usd: Decimal | None
    conflicting_usd: Decimal | None
    observed_models: tuple[str, ...]
    provider: str | None
    reason: str | None
    retry: bool
    unselected: bool


class Receipt(Settings):
    task: TaskKey | None
    pr: PullRequestKey | None
    bucket: Literal["assigned", "shared", "unassigned"]
    runs: int
    delivered: int
    draft: int
    merged: int
    changed: int
    reworked: int
    unknown_outcomes: int
    elapsed_seconds: float | None
    provider_seconds: float | None
    direct: int
    direct_priced: int
    panels: int
    incomplete_panels: int
    direct_usd: Decimal | None
    panel_usd: Decimal | None
    reported_usd: Decimal | None
    unsuccessful_usd: Decimal | None
    retry_usd: Decimal | None
    unselected_usd: Decimal | None
    stages: dict[str, Decimal | None]
    lines: tuple[Line, ...]


class DeliveryCohort(Settings):
    day: date
    kind: str
    complexity: Complexity
    recipe: str
    revision: str
    actors: tuple[str, ...]
    basis: str
    samples: int
    median_usd: Decimal
    p90_usd: Decimal
    median_seconds: float
    p90_seconds: float
    retries: int
    reworked: int


class Receipts(Settings):
    dimension: Literal["task", "pr"]
    as_of: AwareDatetime
    gaps: tuple[str, ...]
    reported_usd: Decimal | None
    groups: tuple[Receipt, ...]
    deliveries: tuple[DeliveryCohort, ...]
    excluded: dict[str, int]
