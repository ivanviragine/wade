"""The public Magoo check, run and report fields used for a local review."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from wade.models.magoo_usage import ReviewDetails
from wade.models.review_panel import Disagreement, Sessions


class PullTarget(BaseModel):
    number: int
    base_nwo: str
    hostname: str
    reviewed_head_sha: str
    reviewed_base_sha: str
    comparison_base_sha: str | None = None


class Target(BaseModel):
    kind: Literal["branch", "pr"]
    label: str
    base: str
    checkout_revision: str
    base_revision: str
    files_changed: int
    diff_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    material_digest: str = Field(pattern="^[0-9a-f]{64}$")
    omissions: int
    pull_request: PullTarget | None


class Seat(BaseModel):
    id: str
    stage: str
    tool: str
    model: str | None
    effort: str | None
    companies: tuple[str, ...]
    route_notice: str | None = None
    restrictions: dict[str, str]
    search_commands: bool
    skills: tuple[str, ...]
    mcp: tuple[str, ...]
    lenses: tuple[str, ...]


class Method(BaseModel):
    recipe: str
    seats: tuple[Seat, ...]
    provider_overrides: dict[str, tuple[str, ...] | None] = Field(default_factory=dict)
    max_sessions: int = Field(gt=0)
    mcp_digests: dict[str, str]
    related_repositories: tuple[dict[str, str], ...]
    require_baseline_isolation: bool = False


class Preview(Method):
    root: str
    inputs_digest: str
    plan_id: str = Field(pattern="^[a-f0-9]+$")
    target: Target
    prior: int | None
    turn_timeout: float = Field(gt=0, le=21600)
    post: Literal["never"]
    repo_workspace: Literal["owned"]
    refusals: tuple[str, ...]

    def method(self) -> Method:
        return Method.model_validate(
            self.model_dump(exclude={"require_baseline_isolation", "provider_overrides"})
        )


class Reconciliation(BaseModel):
    baseline_seal_intact: bool


class Receipts(BaseModel):
    recipe: str
    method_version: str = Field(min_length=1)
    overall_passed: bool
    reasons: tuple[str, ...]
    reconciler: Reconciliation


class Finding(BaseModel):
    id: str = Field(min_length=1)
    priority: Literal["P0", "P1", "P2", "P3"]
    status: Literal["open", "resolved", "dismissed", "refuted", "unconfirmed"]
    severity: str | None = None
    title: str = Field(min_length=1)
    location: str = Field(min_length=1)
    evidence: str
    impact: str
    action: str


class HeldBack(BaseModel):
    finding: Finding


class History(BaseModel):
    run: int = Field(gt=0)
    recipe: str
    prior: int | None
    target: Target
    usage_summary_v1: object = None
    insights_v1: object = None
    usage: object = None
    phases: object = None
    preview: object = None
    impact: object = None
    follow_up: object = None


class Unclassified(BaseModel):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    location: str
    evidence: str


class Incomplete(BaseModel):
    previous_plan_id: str | None = None
    effective_preview: Preview | None = None
    plan_id: str | None = None
    recipe: str | None = None
    target: Target | None = None
    seats: tuple[Seat, ...] | None = None
    prior: int | None = None
    findings: tuple[Finding, ...] = ()
    held_back: tuple[HeldBack, ...] = ()
    unclassified: tuple[Unclassified, ...] = ()
    disagreements: tuple[Disagreement, ...] = ()
    run: int = Field(gt=0)
    trustworthy: Literal[False]
    exit_code: Literal[4]
    gate_reasons: tuple[str, ...]


class Refused(BaseModel):
    run: None = None  # A numbered run is not a pre-launch refusal.
    exit_code: Literal[2]
    outcome: Literal["error"]
    trustworthy: Literal[False]
    gate_passed: None
    error: str = Field(min_length=1)


class Result(History):
    previous_plan_id: str | None = None
    effective_preview: Preview | None = None
    plan_id: str
    seats: tuple[Seat, ...]
    exit_code: int
    trustworthy: bool
    gate_passed: bool
    gate_reasons: tuple[str, ...]
    classification_errors: tuple[str, ...]
    classification_status: Literal["clean", "findings"]
    status: Literal["clean", "findings"]
    receipts: Receipts
    findings: tuple[Finding, ...]
    held_back: tuple[HeldBack, ...]
    disagreements: tuple[Disagreement, ...]


class MagooReview(BaseModel):
    """Keep enough evidence to identify a prior run without copying its prompts."""

    plan: Preview
    previous_plan_id: str | None = Field(None, exclude_if=lambda v: v is None)
    owner: int
    run_id: int | None = None
    method_version: str | None = None
    exit_code: int | None = Field(None, exclude_if=lambda v: v is None)
    held_blockers: int = Field(0, exclude_if=lambda v: not v)
    blockers: tuple[str, ...] = ()
    open_blockers: tuple[Finding, ...] = Field((), exclude_if=lambda v: not v)
    unclassified: tuple[Unclassified, ...] = Field((), exclude_if=lambda v: not v)
    disagreements: tuple[Disagreement, ...] = ()
    sessions: Sessions | None = None
    details: ReviewDetails | None = Field(None, exclude_if=lambda v: v is None)


class RecipeSeat(BaseModel):
    id: str
    tool: str | None
    model: str | None
    effort: str | None
    lenses: Literal["all"] | tuple[str, ...]


class RecipeInfo(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    source: Literal["starters", "project", "user"]
    description: str
    priority: Literal["P0", "P1", "P2", "P3"]
    confidence: int = Field(ge=0, le=100)
    rigor: Literal["standard", "strict"]
    seats: tuple[RecipeSeat, ...]


class RecipeCatalog(BaseModel):
    schema_version: Literal[1]
    recipes: tuple[RecipeInfo, ...]
