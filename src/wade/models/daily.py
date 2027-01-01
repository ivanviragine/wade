"""Facts for personal use. None of these records approve work or satisfy a review."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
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


def latest_task_reading(
    readings: Mapping[str, TaskFact], current: Iterable[TaskFact]
) -> tuple[str, TaskFact] | None:
    """A linked lookup can refresh a task's details without observing who owns it."""
    if not readings:
        return None
    alias, latest = max(
        readings.items(),
        key=lambda row: (row[1].observed_at, row[1].closed or row[1].assigned is False),
    )
    if latest.assigned is None:
        assigned = max(
            (task for task in current if task.assigned is not None),
            key=lambda task: (task.observed_at, task.assigned is False),
            default=None,
        )
        if assigned:
            latest = latest.model_copy(update={"assigned": assigned.assigned})
    return alias, latest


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
    team_requested: bool = False
    follow_up: bool = False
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

    def same_merge(self, other: PullFact) -> bool:
        return (
            self.state == other.state == "merged"
            and self.merged_at is not None
            and (self.key, self.node_id, self.head, self.merged_at)
            == (other.key, other.node_id, other.head, other.merged_at)
        )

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
    tool: str = ""  # Who writes it, by tool ID.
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
    project: str = ""  # The repository whose checkout it is about.
    id: str
    title: str
    evidence: str
    command: str


class Part(_Fact):
    """What one repository has of a piece of work that several of them can share."""

    lists: bool = False  # Its tracker or verified local link has the task.
    linked: bool = False  # This observation came from the checkout's saved link.
    task: TaskFact | None = None  # The local observation when it differs from the grouped one.
    holds: bool = False  # A checkout, a PR or a commit is here. The others only list the task.
    pulls: tuple[str, ...] = ()  # By URL.
    observations: dict[str, PullFact] = Field(
        default_factory=dict
    )  # Only where the local PR differs.
    commits: tuple[int, ...] = ()  # By position. Two forks can have the same commit.


class Work(BaseModel):
    """One verified task, distinct PR or independent checkout."""

    project: str
    task: TaskFact | None = None
    local: list[LocalWork] = Field(default_factory=list)
    pulls: list[PullFact] = Field(default_factory=list)
    commits: list[Evidence] = Field(default_factory=list)
    # The other repositories with this task in their tracker, or this PR, and no checkout of it.
    also: tuple[str, ...] = ()
    # Those of them that have the task itself, so it can start there. A shared PR is not enough.
    listed: tuple[str, ...] = Field((), exclude=True)
    parts: dict[str, Part] = Field(default_factory=dict)  # For each of its places.
    task_source: str | None = None
    # A tracker can know the task was closed or reassigned without listing it in Today.
    task_observations: dict[str, tuple[Registration, TaskFact]] = Field(
        default_factory=dict, exclude=True
    )
    # Current eligibility evidence can change what is actionable without granting the reader work.
    task_readings: dict[str, TaskFact] = Field(default_factory=dict)
    pull_sources: dict[str, tuple[str, ...]] = Field(default_factory=dict, exclude=True)
    link_tasks: dict[str, TaskFact] = Field(default_factory=dict, exclude=True)
    follow_ups: tuple[ScopeReminder, ...] = ()
    suggestion: str | None = None
    status_event: StatusEvent | None = None
    status_mode: StatusMode | None = None
    status_reason: str | None = None
    status_result: str | None = None
    suggestion_project: str | None = None
    # Bind actions to the registrations used for this observation. Never serialize them.
    registrations: dict[str, Registration] = Field(default_factory=dict, exclude=True)
    command: str | None = None
    command_repositories: dict[str, str] = Field(default_factory=dict, exclude=True)
    uncertain: bool = False
    waiting_for: tuple[str, ...] = ()
    mergeable: bool = Field(False, exclude=True)  # Nothing observed holds its PR back.
    unblocked: PullFact | None = Field(None, exclude=True)  # The merge its task waited for.
    unblocked_in: tuple[str, ...] = Field((), exclude=True)  # The repositories with that PR.

    @property
    def pr_number(self) -> int | None:
        return self.pulls[0].key.number if len(self.pulls) == 1 else None

    @property
    def projects(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys([self.project, *(row.project for row in self.local)]))

    @property
    def places(self) -> tuple[str, ...]:
        """Every repository whose own view shows this work."""
        return (*self.projects, *self.also)

    @property
    def holders(self) -> tuple[str, ...]:
        """Those whose own work this is. Its PRs and checkouts are no news anywhere else."""
        found = tuple(a for a in self.places if a in self.parts and self.parts[a].holds)
        return found or self.places

    def seen_by(self, pull: PullFact) -> tuple[str, ...]:
        """The repositories with this PR. A shared task can have PRs in several of them."""
        found = (a for a in self.places if a in self.parts and pull.url in self.parts[a].pulls)
        return tuple(found) or self.holders

    def hides_task(self, places: Iterable[str]) -> bool:
        """One of them has its PR or checkout, and a tracker that does not show the task there."""
        return bool(self.task) and any(a in self.parts and not self.parts[a].lists for a in places)

    @property
    def readers(self) -> tuple[str, ...]:
        """The repositories that can say what the task is about."""
        return tuple(a for a in self.places if not self.hides_task((a,))) or self.places

    def cleared_by(self, places: Iterable[str]) -> str | None:
        """The merged PR that its task waited for, if every one of them has it."""
        if self.unblocked and set(places) <= set(self.unblocked_in):
            return f"PR #{self.unblocked.key.number} merged"
        return None

    def dependencies_match(self, task: TaskFact | None) -> bool:
        """A different task observation must have the same dependency facts to keep a merge."""
        current = self.task
        if current is None or task is None:
            return current is task
        return (current.key, current.prerequisites, current.cleared) == (
            task.key,
            task.prerequisites,
            task.cleared,
        )

    def only(self, alias: str) -> Work:
        """The same work with nothing of any other repository. Derived facts need a new look."""
        part = self.parts.get(alias, Part())
        task = (part.task or self.task) if part.lists else None
        unblocked = (
            self.unblocked if alias in self.unblocked_in and self.dependencies_match(task) else None
        )
        urls = (*part.pulls, unblocked.url) if unblocked else part.pulls
        update: dict[str, object] = {
            "project": alias,
            "parts": {alias: part.model_copy(update={"commits": tuple(range(len(part.commits)))})},
            "also": (),
            "listed": (alias,) if alias in self.listed else (),
            "command_repositories": {alias: self.command_repositories[alias]}
            if alias in self.command_repositories
            else {},
            "registrations": {alias: self.registrations[alias]}
            if alias in self.registrations
            else {},
            "link_tasks": {alias: self.link_tasks[alias]} if alias in self.link_tasks else {},
            "unblocked": unblocked,
            "unblocked_in": (alias,) if unblocked else (),
            "task": task,
            "task_source": alias if task and not part.linked else None,
            "task_observations": {alias: self.task_observations[alias]}
            if alias in self.task_observations
            else {},
            "task_readings": {alias: self.task_readings[alias]}
            if alias in self.task_readings
            else {},
            "local": [row for row in self.local if row.project == alias],
            "pulls": [
                part.observations.get(pull.url, pull)
                for pull in self.pulls
                if pull.url in part.pulls
            ],
            "pull_sources": {
                url: (alias,)
                if url in part.observations or alias in self.pull_sources.get(url, ())
                else ()
                for url in urls
            },
            "commits": [self.commits[index] for index in part.commits],
            "follow_ups": tuple(r for r in self.follow_ups if r.project == alias),
            "waiting_for": (),
            "mergeable": False,
        }
        if self.suggestion_project != alias:
            update |= dict.fromkeys(
                (
                    "suggestion",
                    "status_event",
                    "status_mode",
                    "status_reason",
                    "status_result",
                    "suggestion_project",
                    "command",
                )
            )
        return self.model_copy(update=update)

    def split(self) -> tuple[str, ...]:
        """The repositories that have a part of it and not all. Usually there are none."""
        full = [len(self.local), len(self.pulls), len(self.commits), len(self.follow_ups)]
        return tuple(
            alias
            for alias in self.holders
            if alias in self.parts
            for own in [self.only(alias)]
            if own.task != self.task
            or own.pulls != self.pulls
            or [len(own.local), len(own.pulls), len(own.commits), len(own.follow_ups)] != full
        )

    @property
    def homes(self) -> tuple[str, ...]:
        """Every repository where its task can be planned or started."""
        return (*self.projects, *self.listed)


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
    rank: int = Field(9, exclude=True)  # The lowest one is the most urgent.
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


class TrackerReading(_Fact):
    tracker: Tracker | None
    origin: str | None


class Daily(_Fact):
    date: date
    work: tuple[Work, ...]
    attention: tuple[Action, ...]
    coverage: tuple[Coverage, ...]
    rules: dict[str, Exclusions] = Field(default_factory=dict, exclude=True)
    trackers: dict[str, TrackerReading] = Field(default_factory=dict, exclude=True)
    registered: str = Field("", exclude=True)  # Which repositories its aliases stand for.
    marks: dict[str, str] = Field(default_factory=dict, exclude=True)  # The same for each of them.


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
