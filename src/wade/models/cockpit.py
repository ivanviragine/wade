"""Views and selections for one local cockpit. A selection never grants approval."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import uuid4

from crossby.models.usage import UsageStatus
from pydantic import AwareDatetime, Field

from wade.models.activity import Alias, Exclusions
from wade.models.availability import Availability, Quota
from wade.models.brief import Brief
from wade.models.cockpit_projects import ProjectPanel
from wade.models.comment_advice import Suggestion
from wade.models.continuity import PullRequestKey, Recovery
from wade.models.daily import Action, ReportLine, Standup, TrackerReading, Work
from wade.models.insights import Insights
from wade.models.job import MOST_FINDINGS, Answer, Fact, FollowUp, JobState, LaunchStatus, Question
from wade.models.outcomes import Counts, Review
from wade.models.published import ReviewSignal
from wade.models.receipts import Receipt
from wade.models.recipe import Settings
from wade.models.repo_groups import Key
from wade.models.run import FeedbackItem, Finding
from wade.models.stage import WorkflowStage
from wade.models.steps import Step
from wade.models.usage_alerts import UsageAlert

Offer = Literal["merge", "review", "update", "cleanup", "ci", "feedback", "work"]


class Control(Settings):
    """The server chooses a target. This ID selects it, without conveying approval."""

    id: str = Field(default_factory=lambda: uuid4().hex)
    kind: (
        Literal[
            "start",
            "adopt",
            "link",
            "task",
            "pr",
            "resume",
            "ask",
            "status",
            "terminal",
            "move",
            "plan",
        ]
        | Offer
    )
    label: str
    project: Alias
    row: int | None = None
    adoption_pull: PullRequestKey | None = None


class Click(Settings):
    id: str
    task_id: str | None = Field(None, min_length=1)
    recipient: str | None = Field(None, min_length=1, max_length=100)
    follow_up: FollowUp | None = None


class Operation(Settings):
    control: Control
    work: Work
    task_id: str | None
    recipient: str | None = None
    follow_up: FollowUp | None = None


class Outcome(Settings):
    message: str
    options: tuple[str, ...] = ()
    refresh: bool = False
    command: str | None = None
    recovery: Recovery | None = None
    job: str | None = None
    refused: bool = False
    terminal_url: str | None = Field(None, repr=False)


class JobView(Settings):
    """One browser action. Its process and terminal ticket stay on the server.

    The message can include a failed setup command's output, as the terminal would show.
    """

    id: str
    project: str
    # The repositories that it is about. It shows where all of them do, and without any everywhere.
    # None is a conversation about every repository, also those that come later.
    projects: tuple[str, ...] | None
    marks: dict[str, str] = Field(default_factory=dict)
    conversation: bool = Field(False, exclude=True)
    approved_registry: str | None = Field(None, exclude=True)
    label: str
    subject: str
    work: str
    adopting_pull: PullRequestKey | None = None
    created: AwareDatetime
    updated: AwareDatetime
    live: bool
    state: JobState | Literal["interrupted"]
    launch: LaunchStatus | None = None
    question: Question | None
    sign_in: str | None = None  # A page of another service that waits for the developer.
    facts: tuple[Fact, ...]
    stages: tuple[WorkflowStage, ...] = ()  # Until the run has steps of its own.
    steps: tuple[Step, ...]
    message: str
    run_id: str | None
    plan: str | None  # The standalone plan this action works on.
    task: str | None  # The new task, when this project's Tasks page can open it.
    applied: bool  # Whether that plan now holds the edit this action carried.
    unfinished: bool  # Whether it ended without an error while its work is still open.
    phase: str | None
    branch: str | None
    pr: str | None
    terminal: str | None  # Changes when the job opens another tool.
    tool: str | None = None  # Who works on it now, by tool ID.
    can_finish: bool
    ready: bool  # The open tool handed over its result. Finishing it continues the work.
    quiet: AwareDatetime | None = None  # Since when an open tool wrote nothing, after a while.


class JobQuery(Settings):
    """The results a page has open. They stay listed, with their full details."""

    open: tuple[Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")], ...] = Field((), max_length=50)
    # Which tab asks, and whether someone is looking at it. Otherwise WADE notifies them.
    viewer: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    watching: bool = False


class JobList(Settings):
    jobs: tuple[JobView, ...]
    alerts: tuple[UsageAlert, ...] = ()
    checked: str = ""  # Changes whenever the WADE check has something new to say.


class JobAnswer(Settings):
    job: str = Field(pattern=r"^[a-f0-9]{32}$")
    answer: Answer


class JobCommand(Settings):
    job: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["stop", "finish", "terminal"]
    terminal: str | None = None  # The session on screen. The next tool never inherits a click.


Group = Literal[
    "you", "working", "started", "todo", "others", "done", "quiet", "earlier"
]  # What Today lists together. The last two stay folded.


class Standing(Settings):
    """Where a piece of work stands, and what comes next."""

    action: Action | None
    group: Group
    steps: tuple[Step, ...] = ()
    headline: str = ""  # What the first unfinished stage says.
    feedback: tuple[str, ...]
    rank: int = 99  # The lowest one is the most urgent.


class Share(Standing):
    """The same for one repository alone, from what it has of a task that others work on too."""

    subject: str  # Its tracker may not show the task that names the work elsewhere.
    waiting_for: tuple[str, ...] = ()


class Card(Standing):
    key: str  # The page address. It selects nothing on the server.
    aliases: tuple[str, ...] = ()  # Its address before it gained a task or a PR.
    checkouts: tuple[str | None, ...] = ()  # One per local row, when live.
    work: Work
    subject: str
    # For each repository that has a part of it and not all.
    shares: dict[str, Share] = Field(default_factory=dict)
    controls: tuple[Control, ...]


class TodayRequest(Settings):
    saved: bool = False  # Answer at once with what this computer already knows.
    first: tuple[Alias, ...] = ()  # The repositories on screen. Their sources go first.


class Overview(Settings):
    day: date
    refreshed: AwareDatetime
    offline: bool
    saved: bool = False  # An earlier reading. The page asks for a fresh one behind it.
    cards: tuple[Card, ...]
    standup: Standup
    availability: Availability
    quota: Quota | None
    brief: Brief = Brief()
    local_reviews: tuple[str, ...] = ()
    review_previews: tuple[str, ...] = ()
    projects: ProjectPanel | None = None  # None on a page for one repository.
    rules: dict[str, Exclusions] = Field(default_factory=dict, exclude=True)
    trackers: dict[str, TrackerReading] = Field(default_factory=dict, exclude=True)
    registered: str = ""  # Which repositories its aliases stand for.
    marks: dict[str, str] = Field(
        default_factory=dict
    )  # The same for each of them, for a chat about only one.


class PastDay(Settings):
    day: date
    observed: tuple[ReportLine, ...]


class StandupRequest(Settings):
    registered: str | None = None
    project: Alias | None = None
    mark: str | None = Field(None, pattern=r"^[a-f0-9]{8}$")
    group: Key | None = None  # A project instead, or the repositories without one.


class StandupReport(Settings):
    today: tuple[ReportLine, ...]
    days: tuple[PastDay, ...]  # Oldest first.


class ReportRequest(Settings):
    project: Alias
    mark: str = Field(pattern=r"^[a-f0-9]{8}$")


class GuideRequest(Settings):
    project: Alias
    run: str = Field(pattern=r"^[a-f0-9]{32}$")


class ChangedFile(Settings):
    path: str
    added: int
    deleted: int


class Guide(Settings):
    """The stages of one delivery, and the actions that make sense now, best first."""

    steps: tuple[Step, ...]
    headline: str = ""
    offers: tuple[Offer, ...] = ()
    notes: tuple[str, ...] = ()
    state: str | None = None  # GitHub's current PR state, when it could be read.
    checks: str | None = None
    decision: str | None = None
    open_threads: int | None = None
    pending: bool = False  # CI, a reviewer or GitHub can still change this by itself.
    checked: AwareDatetime
    # What Today would say about this work after the same reading.
    action: Action | None = None
    waiting_for: tuple[str, ...] = ()
    signals: tuple[ReviewSignal, ...] = ()
    files: tuple[ChangedFile, ...] = ()
    more_files: int = 0


class CodeExcerpt(Settings):
    first: int
    lines: tuple[str, ...]
    url: str


class Findings(Settings):
    """Open feedback on one PR, as the developer reads it before choosing."""

    head: str
    items: tuple[FeedbackItem, ...]
    previous: tuple[str, ...]  # Earlier answers that need another look.
    reviewers: str  # Who one more review round would ask, or empty.
    remaining: int
    excerpts: dict[str, CodeExcerpt] = Field(default_factory=dict)
    quotable: tuple[str, ...] = ()
    most: int = MOST_FINDINGS  # For one run.
    suggestions: tuple[Suggestion, ...] = ()  # What an assistant made of them, if asked.
    assistant: str = ""  # Who would read them. The page says so before the click.


class AccountWindow(Settings):
    """Display fields only. Never forward provider account, pool or window IDs."""

    name: str
    period: str | None
    window_minutes: int | None
    plan: str | None
    used_percent: float | None
    used: int | Decimal | None
    limit: int | Decimal | None
    unit: str | None
    unlimited: bool
    resets_at: AwareDatetime | None
    reset_label: str | None


class AccountReading(Settings):
    tool: str
    tool_id: str
    status: UsageStatus
    observed_at: AwareDatetime | None
    plan: str | None
    windows: tuple[AccountWindow, ...]
    paid_cents: int | None


class Accounts(Settings):
    readings: tuple[AccountReading, ...]


class UsageEntry(Settings):
    """One reconciled WADE attempt, without internal IDs or provider payloads."""

    stage: str
    actor: str
    started: AwareDatetime
    outcome: str
    source: Literal["crossby", "local", "missing"]
    scope: Literal["invocation", "session"] | None
    input_tokens: int | None
    output_tokens: int | None
    cached_tokens: int | None
    total_tokens: int | None
    premium_requests: int | None
    tool_steps: int | None
    reported_usd: float | None


class TokenCount(Settings):
    tokens: int | None
    reported: int


class Usage(Settings):
    entries: tuple[UsageEntry, ...]
    invocations: int
    sessions: int
    input: TokenCount
    output: TokenCount
    cached: TokenCount
    total: TokenCount


class ReviewEvidence(Settings):
    stage: str
    head: str | None
    findings: tuple[Finding, ...]
    magoo_run: int | None


class Report(Settings):
    project: Alias
    at: AwareDatetime
    totals: Counts
    insights: Insights | None = None
    receipts: dict[str, tuple[Receipt, ...]] = Field(default_factory=dict)
    usage: Usage
    run_usage: dict[str, Usage]
    reviews: dict[str, tuple[Review, ...]]
    evidence: dict[str, tuple[ReviewEvidence, ...]] = Field(default_factory=dict)
    gaps: tuple[str, ...]
