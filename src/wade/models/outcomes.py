"""Read-only measurements. These never grant review or launch authority."""

from __future__ import annotations

from typing import Literal

from crossby.models.usage_history import RunUsage, UsageAttempt
from pydantic import AwareDatetime, Field

from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.magoo_usage import ReviewDetails
from wade.models.recipe import Settings, Stage
from wade.models.review_panel import Sessions, Signals
from wade.models.task import Complexity


class Execution(Settings):
    """One actual attempt, or one native panel whose constituent IDs aren't public."""

    id: str
    stage: str
    actor: str
    started: AwareDatetime
    finished: AwareDatetime | None
    target: str | None
    base: str | None
    outcome: str
    round: int
    focused: bool
    covers_task: bool | None = None
    docs: str | None = None
    docs_valid: bool | None = None
    blockers: int = 0
    advisory: int = 0
    source: Literal["crossby", "local", "panel", "missing"]
    link: tuple[str, str, str | None] | None = Field(None, exclude=True)
    signals: Signals | None = Field(None, exclude=True)
    retry: bool = Field(False, exclude=True)
    provider_seconds: float | None = Field(None, exclude=True)
    fallback: RunUsage | None = Field(None, exclude=True)
    panel_key: str | None = Field(None, exclude=True)
    magoo: ReviewDetails | None = Field(None, exclude=True)
    provider_outcome: str | None = Field(None, exclude=True)
    usage: RunUsage | None = None
    sessions: Sessions | None = None


class Review(Settings):
    stage: Stage
    target: str | None
    result: str
    rounds: int
    focused: int = 0
    reviewers: dict[str, str] = Field(default_factory=dict)
    blockers: int = 0
    advisory: int = 0
    revised: bool = False
    resolved_threads: int = 0
    addressed: int = 0
    disputed: int = 0


class Downstream(Settings):
    state: str
    head: str
    base: str
    changed_head: bool
    changed_base: bool
    merged_at: AwareDatetime | None


class Sample(Settings):
    title: str | None = Field(None, exclude=True)
    id: str
    kind: str
    task: TaskKey | None
    recipe: str
    revision: str
    complexity: Complexity | None
    planning: str
    had_plan: bool
    phase: str
    started: AwareDatetime | None
    elapsed_seconds: float | None
    interventions: int
    repairs: int
    attempts: tuple[str, ...]
    selected_alternative: str | None = None
    reviews: tuple[Review, ...]
    pr: PullRequestKey | None = None
    delivered: AwareDatetime | None = None
    draft: bool | None = None
    downstream: Downstream | None = None
    feedback: dict[str, int] = Field(default_factory=dict)


class Counts(Settings):
    samples: int
    delivered: int
    merged_unchanged: int
    changed: int
    missing_outcome: int
    attempts: int
    failed_attempts: int
    missing_cost: int
    partial_panels: int
    reported_usd: float | None
    median_elapsed_seconds: float | None
    missing_elapsed: int
    interventions: int
    repairs: int
    reworked: int


class Comparison(Counts):
    kind: str
    complexity: Complexity | None
    had_plan: bool
    dimension: Literal["recipe", "pair", "reviewer"]
    name: str
    stage: Stage | None
    completed_reviews: int = 0


class Statistics(Settings):
    owner_calls: tuple[UsageAttempt, ...] = Field((), exclude=True)
    as_of: AwareDatetime
    gaps: tuple[str, ...]
    totals: Counts
    comparisons: tuple[Comparison, ...]
    samples: tuple[Sample, ...]
    attempts: tuple[Execution, ...]
