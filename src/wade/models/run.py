"""Durable facts about one delivery, independent of agent sessions and terminals."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from crossby.models.usage_history import RunUsage
from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

from wade.models.comitia import ComitiaReview
from wade.models.config import StatusEvent
from wade.models.continuity import Checkout, PullRequestKey, TaskKey
from wade.models.magoo import MagooReview, Method
from wade.models.plan_bundle import PlanBundle
from wade.models.recipe import (
    AcceptedPlan,
    DeliveryTarget,
    Participant,
    Preview,
    Requirements,
    ResolvedRecipe,
    Scaffold,
    Settings,
)
from wade.models.task import Complexity

Phase = Literal["preparing", "planning", "writing", "closing", "decision", "parked", "published"]
Stage = Literal[
    "writer",
    "alternative",
    "test_writer",
    "docs_writer",
    "planner",
    "plan_review",
    "implementation_review",
    "docs",
    "summary",
    "pr_review",
    "scope_check",
    "ask_chat",
    "heads_up",
    "comments",
    "discussion",
]


def unset(value: object) -> bool:
    """Omit a newer field at its default, so an earlier v2 build can read ordinary records."""
    return not value


class StatusAction(Settings):
    when: StatusEvent
    status: str


class Authorization(Settings):
    """What the operator agreed to, including the exact inputs for a later question."""

    action: str
    evidence: str
    description: str
    status_actions: tuple[StatusAction, ...] = ()
    request_review: bool = False
    at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))


class Decision(Settings):
    question: Authorization
    approved: bool


class FeedbackResponse(Settings):
    item: int = Field(gt=0)
    outcome: Literal["fixed", "disputed"]
    evidence: str = Field(min_length=1, max_length=4000)


def _question_text(value: str) -> str:
    if not value.strip() or not value.replace("\n", "").isprintable():
        raise ValueError("Supply a nonempty question without control characters.")
    return value.strip()


QuestionText = Annotated[str, Field(max_length=1000), AfterValidator(_question_text)]


class QuestionPost(Settings):
    """Record the recipient and destination before sending a GitHub comment."""

    issue_id: str
    sender_id: str
    login: str
    recipient_id: str
    comment_id: str | None = None
    url: str | None = None


class ScopeQuestion(Settings):
    """Clarification for a parked writer. Distinct from a request for authority."""

    text: QuestionText
    tag: str = Field(default_factory=lambda: "wade-" + uuid4().hex[:10])
    scope: str
    fingerprint: str
    post: QuestionPost | None = None


class Submission(Settings):
    """A writer can describe a correction or dispute, never approve it."""

    ticket: str
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    explanation: str = Field(default="", max_length=16000)
    park: bool = False
    question: QuestionText | None = None
    responses: tuple[FeedbackResponse, ...] = ()

    @property
    def review_evidence(self) -> str:
        if not self.responses:
            return self.explanation
        return self.model_dump_json(include={"explanation", "responses"})


class Reply(Settings):
    kind: Literal["progress", "repair", "decision", "parked", "published"]
    message: str
    question: Authorization | None = None


class Finding(Settings):
    description: str
    paths: tuple[str, ...]
    blocking: bool


class Coverage(Settings):
    """Public summary and task coverage when the recipe skips documentation advice."""

    summary: str
    findings: tuple[Finding, ...]
    risks: tuple[str, ...]
    covers_task: bool

    def assessment(self, *, advisory: bool = False) -> Assessment:
        if isinstance(self, Assessment):
            if advisory and any(item.blocking for item in self.findings):
                return self.model_copy(
                    update={
                        "findings": tuple(
                            item.model_copy(update={"blocking": False}) for item in self.findings
                        )
                    }
                )
            return self
        return Assessment(**self.model_dump(), docs="not_applicable", docs_reason="", docs_paths=())


class Assessment(Coverage):
    docs: Literal["updated", "not_needed", "missing", "not_applicable"]
    docs_reason: str
    docs_paths: tuple[str, ...]


class Edit(Settings):
    """An exact replacement. Empty before is valid only when creating a file."""

    path: str = Field(pattern=r"^[^\x00-\x1f]+$")
    before: str
    after: str = Field(min_length=1)
    supporting: bool = False


class Changes(Settings):
    edits: tuple[Edit, ...] = Field(min_length=1)


class Proposal(Changes):
    summary: str = Field(min_length=1, max_length=1000, pattern=r"\S")


class Alternative(BaseModel):
    label: Literal["A", "B"]
    branch: str
    checkout: Path
    prepared: bool = False
    attempt_id: str | None = None
    head: str | None = None
    summary: str = ""
    problem: str | None = None


class Comparison(BaseModel):
    start: str
    fingerprint: str
    scope: str
    options: tuple[Alternative, Alternative]
    selected: Literal["A", "B", "writer"] | None = None


class Regression(Changes):
    check: int = Field(ge=1)
    expected_failure: str = Field(min_length=6, max_length=500, pattern=r"\S")


class TestFirst(Settings):
    command: str
    paths: tuple[str, ...]
    tree: str
    expected_failure: str
    observed: bool = False


class Attempt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(default_factory=lambda: "wade:" + uuid4().hex)
    started: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    finished: AwareDatetime | None = None
    stage: Stage
    participant: Participant | None = None
    comitia: ComitiaReview | None = None
    magoo: MagooReview | None = None
    material: str
    round: int = 0
    focused: bool = False
    head: str | None = None
    base: str | None = None
    scope: str | None = None
    explanation: str = ""
    outcome: Literal[
        "running", "succeeded", "failed", "cancelled", "timed_out", "invalid_output"
    ] = "running"
    assessment: Assessment | None = None
    incomplete: str | None = Field(None, exclude_if=unset)
    warning: str | None = Field(None, exclude_if=unset)
    continued: bool = Field(False, exclude_if=unset)
    retry_requested: bool = Field(False, exclude_if=unset)
    docs_valid: bool | None = None
    usage: RunUsage | None = None
    provider_outcome: str | None = Field(None, exclude_if=lambda v: v is None)
    provider_seconds: float | None = Field(
        None, ge=0, allow_inf_nan=False, exclude_if=lambda v: v is None
    )
    retry_of: str | None = Field(None, exclude_if=lambda v: v is None)

    extra_round: bool = Field(False, exclude_if=unset)

    def link_retry(self, history: list[Attempt] | tuple[Attempt, ...]) -> None:
        prior = next((a for a in reversed(history) if a.stage == self.stage), None)
        if (
            prior
            and prior.outcome in {"failed", "timed_out", "invalid_output"}
            and prior.head == self.head
            and prior.base == self.base
            and prior.material == self.material
            and prior.scope == self.scope
            and prior.explanation == self.explanation
        ):
            self.retry_of = prior.id

    @property
    def spends_round(self) -> bool:
        return self.outcome == "succeeded" and not self.focused and not self.incomplete


class ProposedTask(Settings):
    filename: str
    title: str
    complexity: Complexity
    base: str
    depends_on: tuple[str, ...]
    requirements: Requirements = ()


class PlanPermission(Settings):
    """The optional publication limit approved at the start of planning."""

    destination: str
    repository_id: str | None
    base: str
    limit: int = Field(ge=1, le=50)
    drafts: bool


class PlanItem(ProposedTask):
    revision: str
    config_digest: str
    recipe: str
    existing: TaskKey | None = None


class PlanOffer(Settings):
    destination: str
    repository: str | None
    repository_id: str | None
    parent: TaskKey | None
    tasks: tuple[PlanItem, ...]
    drafts: bool
    content: str


class PlanPublication(BaseModel):
    """One approved proposal. Save a task or PR intent before sending each request."""

    offer: PlanOffer
    pending: str | None = None
    created: dict[str, TaskKey] = {}
    heads: dict[str, str] = {}
    drafts: dict[str, Scaffold] = {}
    complete: bool = False


class PlanRun(BaseModel):
    """One reviewed bundle, with or without a tracker task at launch."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    updated: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    root: Path
    common: Path
    checkout: Path
    origin: str
    target: DeliveryTarget
    recipe: ResolvedRecipe
    methods: dict[str, str]
    brief: str
    scope_digest: str
    requirements: Requirements = ()
    options: tuple[str, ...] = ()
    approach: str | None = None
    task: TaskKey | None = None
    custom_id: str | None = None
    inline: bool = False
    supplied: bool = False
    branch: str | None = None
    controller: int | None = None
    job: str | None = Field(None, exclude_if=unset)
    phase: Literal["planning", "submitted", "blocked", "ready"] = "planning"
    ticket: str = Field(default_factory=lambda: uuid4().hex)
    bundle: PlanBundle | None = None
    tasks: tuple[ProposedTask, ...] = ()
    explanation: str = ""
    feedback: str = ""
    attempts: list[Attempt] = []
    approvals: list[Authorization] = []
    reviewed_members: dict[str, str] = {}
    accepted: dict[str, AcceptedPlan] = {}
    permission: PlanPermission | None = None
    publication: PlanPublication | None = None


class PlanInput(Settings):
    bundle: PlanBundle
    explanation: str = Field(default="", max_length=16000)


class ReviewReport(Settings):
    """A local PR assessment, bound to the actual reviewed revision."""

    id: str = Field(min_length=1)
    head: str
    base: str | None = None
    findings: tuple[Finding, ...]
    incomplete: bool = Field(False, exclude_if=unset)


class FeedbackItem(Settings):
    id: str = Field(min_length=1)
    source: Literal["github", "report"]
    revision: str
    text: str
    paths: tuple[str, ...]
    url: str | None = None
    resolved: bool = False
    can_resolve: bool = False
    outdated: bool = False
    line: int | None = Field(None, exclude_if=unset)  # In the new file, or where it was once.
    answered: bool = Field(False, exclude_if=unset)  # The developer wrote the last comment.


class Feedback(BaseModel):
    """A numbered selection frozen at launch, with per-thread observations."""

    model_config = ConfigDict(extra="forbid")
    items: tuple[FeedbackItem, ...]
    resolve: tuple[str, ...]
    draft: bool
    notes: dict[str, str] = Field({}, exclude_if=unset)  # What the developer says about an item.
    unanswered: dict[str, str] = Field({}, exclude_if=unset)  # Thread ID to selected revision.
    outcomes: dict[
        str,
        Literal["pending", "resolved", "changed", "unconfirmed", "open", "disputed", "addressed"],
    ] = {}


class ReviewRequest(Settings):
    """One GitHub operation in the group requested for this PR head."""

    head: str
    recipients: tuple[str, ...]
    bot: bool = False
    at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))


class PublishedReview(Settings):
    """One published PR has one shared budget across follow-ups and local clones."""

    pr: PullRequestKey
    limit: int = Field(ge=0)
    node_id: str | None = None
    reviewers: tuple[str, ...] = ()
    bots: tuple[str, ...] = ()
    automatic: tuple[str, ...] = ()
    requests: tuple[ReviewRequest, ...] = ()
    heads: tuple[str, ...] = ()
    reports: tuple[ReviewReport, ...] = ()
    magoo_profile: str | None = None
    magoo_expected: bool = False
    attempts: tuple[Attempt, ...] = ()


class Verdict(Settings):
    review: Assessment
    draft: bool = False
    partial: bool = False
    incomplete_review: bool = Field(False, exclude_if=unset)


class CheckResult(Settings):
    command: str
    inputs: str
    passed: bool
    detail: str
    head: str | None = Field(None, exclude_if=unset)
    base: str | None = Field(None, exclude_if=unset)
    at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))


class Pull(Settings):
    external: bool = Field(False, exclude_if=unset)
    key: PullRequestKey
    node_id: str = Field(min_length=1)
    url: str
    branch: str
    head: str
    base: str
    base_head: str | None = None
    body: str
    draft: bool
    state: Literal["OPEN", "MERGED", "CLOSED"]
    closing: tuple[str, ...] = ()
    merged_at: AwareDatetime | None = None
    merge_commit: str | None = None


class Publication(BaseModel):
    """Keep requested operations separate from observed results."""

    repository_id: str | None = None
    expected: str | None = None
    closing: tuple[str, ...] = ()
    pushing: str | None = None
    pushed: str | None = None
    creating: str | None = None
    editing: str | None = None
    promoting: bool = False
    confirmed: Pull | None = None
    reviewed_base: str | None = None
    covers_task: bool = False
    delivered: AwareDatetime | None = None


class Adoption(Settings):
    """Pinned Git inputs for a copy. The original checkout is never the writer's."""

    source: Checkout
    tree: str
    remote_only: bool = False
    omit: tuple[str, ...] = ()
    applied: bool = False


class Run(BaseModel):
    """Only the active controller updates this record. A closed tool can be replaced."""

    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    created: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    updated: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    root: Path
    common: Path
    checkout: Path
    checkout_id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    origin: str
    repository: str | None
    branch: str
    start: str
    preview: Preview
    adoption: Adoption | None = None
    pr_branch: str | None = None  # Existing PRs can use a different local checkout branch.
    magoo: dict[str, Method] = {}
    methods: dict[str, str]
    pr: PullRequestKey | None = None
    phase: Phase = "preparing"
    controller: int | None = Field(default=None, gt=0)
    # The browser action that owns this controller, if any.
    job: str | None = Field(None, exclude_if=unset)
    writer: int | None = Field(default=None, gt=0)
    prepared: bool = False
    setup_completed: int | None = 0  # None when reusing an already prepared checkout.
    setup_in_progress: bool = False
    next_action: str | None = None
    approvals: list[Authorization] = []
    knowledge_receipts: set[str] = set()
    status_actions: tuple[StatusAction, ...] = ()
    start_status: str = ""
    request_review: bool = False
    attempts: list[Attempt] = []
    test_first: TestFirst | None = None
    comparison: Comparison | None = None
    scope_question: ScopeQuestion | None = None
    repairs: int = 0
    ticket: str = Field(default_factory=lambda: uuid4().hex)
    submission: Submission | None = None
    reply: Reply | None = None
    fingerprint: str | None = None
    reply_fingerprint: str | None = None
    trusted: DeliveryTarget | None = None
    head: str | None = None
    checks: list[CheckResult] = []
    last_failure: str | None = None
    publication: Publication = Publication()
    instructions: str | None = None
    feedback: Feedback | None = None
    retry_closing: bool = False
    # Sync the base and recheck. No new work was asked for.
    update_only: bool = Field(False, exclude_if=unset)

    @property
    def destination_branch(self) -> str:
        return self.pr_branch or self.branch

    def matches_pr(self, pr: Pull) -> bool:
        """The same GitHub PR can have new commits. A reused number can name another PR."""
        saved = self.publication.confirmed
        return saved is not None and self.pr == saved.key == pr.key and saved.node_id == pr.node_id
