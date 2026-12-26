"""Facts for personal use. None of these records approve work or satisfy a review."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from wade.models.activity import Evidence, Exclusions, Location, Registration
from wade.models.availability import Availability, Interval, Quota
from wade.models.config import StatusEvent, StatusMode, Tracker
from wade.models.continuity import Checkout, Checkpoint, PullRequestKey, Snapshot, TaskKey
from wade.models.project import BoardPosition
from wade.models.published import ReviewSignal


class _Fact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TaskFact(_Fact):
    key: TaskKey
    title: str
    status: str
    board_status: str | None = None
    board: BoardPosition | None = Field(default=None, exclude=True)
    closed: bool
    observed_at: AwareDatetime
    custom_id: str | None = None
    list_id: str | None = None
    url: str | None = None
    assigned: bool | None = None
    blocked: bool | None = False
    prerequisites: tuple[str, ...] = Field(default=(), exclude=True)
    cleared: tuple[TaskKey, ...] = Field(default=(), exclude=True)  # Closed blockers on GitHub.
    due: date | None = None
    priority: int | None = None
    estimate_minutes: int | None = Field(default=None, gt=0)

    @property
    def current_status(self) -> str:
        return self.board_status or self.status

    @property
    def selected_status(self) -> str | None:
        """A card without a selection can still belong to an open issue."""
        return self.board_status if self.board else self.current_status


class ReviewFact(_Fact):
    submitted_at: AwareDatetime
    by_viewer: bool
    automated: bool
    state: str
    url: str


class PullFact(_Fact):
    key: PullRequestKey
    node_id: str | None = Field(default=None, min_length=1)
    title: str | None = None  # Absent from an older offline copy.
    url: str
    branch: str
    head_repository: str | None
    head: str
    base: str
    base_head: str | None = None
    state: Literal["draft", "ready", "closed", "merged"]
    created_at: AwareDatetime
    merged_at: AwareDatetime | None = None
    closed_at: AwareDatetime | None = None
    author: bool
    opened_by: str | None = None
    requested: bool
    checks: str | None
    # Of an open PR. Every attempt of a check has another name, so a new failure is not an old one.
    failed: tuple[str, ...] = ()
    decision: str | None
    merge_state: str | None = None  # Whether GitHub's own rules allow the merge.
    open_threads: int | None
    files: int | None = None
    added: int | None = None
    deleted: int | None = None
    # Only of an open PR, and only when complete. Never saved or sent to the page, because a
    # project can exclude some of them.
    paths: tuple[str, ...] = Field(default=(), exclude=True)
    tasks: tuple[TaskKey, ...] = ()
    reviews: tuple[ReviewFact, ...] = ()
    signals: tuple[ReviewSignal, ...] = ()
    commits: tuple[str, ...] = ()

    @property
    def rejected(self) -> bool:
        """Whether anyone's latest review of this commit asks for changes. A merge checks it too."""
        results = {
            (item.name, item.bot): item.result
            for item in self.signals
            if item.head == self.head and item.result != "commented"
        }
        return "changes requested" in results.values()


class Feed(_Fact):
    observed_at: AwareDatetime
    since: AwareDatetime | None = None  # The start of the day whose gaps it lists.
    default_branch: str | None = None
    tasks: tuple[TaskFact, ...] = ()
    pulls: tuple[PullFact, ...] = ()
    gaps: tuple[str, ...] = ()


class CachedFeed(_Fact):
    scope: str
    feed: Feed


class EarlierHandoff(_Fact):
    """The PR, if any, of a checkpoint predating the verified checkout tip."""

    saved_at: AwareDatetime
    pr: PullRequestKey | None


class Association(_Fact):
    """An explicit branch link or a PR verified during refresh."""

    checkout: Checkout
    task: TaskFact | None = None
    linked_at: AwareDatetime | None = None
    started_at: AwareDatetime | None = None
    pr: PullRequestKey | None = None
    pr_node_id: str | None = None
    pr_head: str | None = None
    pr_base: str | None = None
    earlier_handoff: EarlierHandoff | None = None
    closed_pr_ids_at_start: tuple[str, ...] = ()

    def matches_pr(self, pull: PullFact) -> bool:
        """Use the same local PR evidence when offering and applying completion."""
        return (
            self.checkout.repository == pull.key.repository
            and self.checkout.branch == pull.branch
            and self.pr == pull.key
            and self.pr_node_id is not None
            and self.pr_node_id == pull.node_id
            and self.pr_head == pull.head
            and self.pr_base == pull.base
        )


class Coverage(_Fact):
    project: str
    source: str
    at: AwareDatetime | None = None
    state: Literal["current", "cached", "unavailable"]
    gaps: tuple[str, ...] = ()


class DeliveryFact(_Fact):
    """Progress without prompts, review bodies or command output."""

    run_id: str
    terminal: str | None = Field(None, exclude=True)
    recipe: str
    phase: str
    base: str
    destination_branch: str
    head: str | None
    pr: PullRequestKey | None
    pr_node_id: str | None = None
    started: bool
    checked_at: AwareDatetime | None
    passed: bool | None
    delivered: AwareDatetime | None
    covers_task: bool
    pending_moves: dict[StatusEvent, str] = Field(default_factory=dict, exclude=True)
    reviewers: tuple[str, ...] = ()
    bots: tuple[str, ...] = ()
    rounds: int = 0
    review_limit: int = 0
    magoo_pending: bool = False
    magoo_base: str | None = None
    local_findings: int = 0
    local_blockers: int = 0  # Those findings that stop a merge.
    question_action: str | None = None
    askable: bool = Field(False, exclude=True)  # Its question can go to the task on GitHub.

    def matches_pr(self, pull: PullFact) -> bool:
        """A task can independently link another PR with the same number."""
        return (
            self.pr == pull.key and self.pr_node_id is not None and self.pr_node_id == pull.node_id
        )

    def reviewed(self, pull: PullFact) -> bool:
        """Its local review findings still describe this exact revision of the PR."""
        return (
            self.matches_pr(pull)
            and (self.head, self.base) == (pull.head, pull.base)
            and (not pull.base_head or self.magoo_base == pull.base_head)
        )


class LocalWork(_Fact):
    project: str
    location: Location
    linked_at: AwareDatetime | None = None
    started_at: AwareDatetime | None = None
    linked_head: str | None = None
    snapshot: Snapshot | None = None
    checkpoint: Checkpoint | None = None
    events: tuple[Evidence, ...] = ()
    delivery: DeliveryFact | None = None
    pr: PullRequestKey | None = None


class ProjectFacts(BaseModel):
    project: Registration
    rules: Exclusions
    primary: Checkout
    tracker: Tracker | None
    automatic_status: bool = False
    handoff_base: str | None = None
    since: AwareDatetime | None = None  # The start of the day these facts describe.
    local: dict[str, LocalWork] = Field(default_factory=dict)
    links: dict[str, Association] = Field(default_factory=dict)
    tasks: dict[TaskKey, TaskFact] = Field(default_factory=dict)
    pulls: dict[PullRequestKey, PullFact] = Field(default_factory=dict)
    hidden: set[str] = Field(default_factory=set)
    historical: set[str] = Field(default_factory=set)
    recheck: set[TaskKey] = Field(default_factory=set, exclude=True)
    conflicts: set[str] = Field(default_factory=set)
    gaps: list[str] = Field(default_factory=list)
    sources: list[Coverage] = Field(default_factory=list)


class ScopeReminder(_Fact):
    id: str
    title: str
    evidence: str
    command: str


class Work(BaseModel):
    """One verified task, distinct PR or independent checkout."""

    project: str
    task: TaskFact | None = None
    local: list[LocalWork] = Field(default_factory=list)
    pulls: list[PullFact] = Field(default_factory=list)
    commits: list[Evidence] = Field(default_factory=list)
    follow_ups: tuple[ScopeReminder, ...] = ()
    suggestion: str | None = None
    status_event: StatusEvent | None = None
    status_mode: StatusMode | None = None
    status_reason: str | None = None
    status_result: str | None = None
    suggestion_project: str | None = Field(None, exclude=True)
    # Bind actions to the registrations used for this observation. Never serialize them.
    registrations: dict[str, Registration] = Field(default_factory=dict, exclude=True)
    command: str | None = None
    uncertain: bool = False
    waiting_for: tuple[str, ...] = ()
    mergeable: bool = Field(False, exclude=True)  # Nothing observed holds its PR back.
    unblocked: PullFact | None = Field(None, exclude=True)  # The merge its task waited for.

    @property
    def pr_number(self) -> int | None:
        return self.pulls[0].key.number if len(self.pulls) == 1 else None

    @property
    def projects(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys([self.project, *(row.project for row in self.local)]))


ActionKind = Literal[
    "checks",
    "feedback",
    "review",
    "merge",
    "continue",
    "link",
    "due",
    "status",
    "follow_up",
    "waiting",
    "blocked",
    "prerequisites",
    "resume",
    "changes",
    "task",
]


class Action(_Fact):
    # Join a recommendation to its exact row within this snapshot, even for
    # two detached checkouts with identical names. Never use as a task ID.
    work_index: int | None = Field(None, exclude=True)
    follow_ups: tuple[ScopeReminder, ...] = ()
    project: str
    projects: tuple[str, ...]
    subject: str
    reason: str
    kind: ActionKind
    task: TaskKey | None = None
    pr: PullRequestKey | None = None
    actionable: bool = True
    unverified_prerequisites: bool = False
    estimate_minutes: int | None = Field(default=None, gt=0)
    command: str | None = None


class Daily(_Fact):
    date: date
    work: tuple[Work, ...]
    attention: tuple[Action, ...]
    coverage: tuple[Coverage, ...]


class NextAction(_Fact):
    action: Action | None
    coverage: tuple[Coverage, ...]
    minutes: int | None = None
    blocked: int = 0
    unknown_estimates: int = 0
    unverified_prerequisites: int = 0
    availability: Availability | None = None
    quota: Quota | None = None


class Scheduled(_Fact):
    slot: Interval
    action: Action


class Remaining(_Fact):
    action: Action
    reason: Literal[
        "blocked",
        "unverified prerequisites",
        "no estimate for this action",
        "unknown availability",
        "no continuous block",
    ]


class TimePlan(_Fact):
    start: date
    end: date
    coverage: tuple[Coverage, ...]
    availability: Availability
    scheduled: tuple[Scheduled, ...]
    remaining: tuple[Remaining, ...]
    available_minutes: int | None
    requested_minutes: int
    overcommitted_minutes: int | None


class ReportLine(_Fact):
    text: str
    evidence: tuple[str, ...]


class Standup(_Fact):
    date: date
    observed: tuple[ReportLine, ...]
    plans: tuple[str, ...]
    coverage: tuple[Coverage, ...]
