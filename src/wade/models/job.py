"""One browser action running in its own process, and the questions it asks."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from wade.models.activity import Registration
from wade.models.cockpit_ask import AskOperation
from wade.models.cockpit_calendar import CalendarOperation
from wade.models.cockpit_projects import AddOperation
from wade.models.cockpit_settings import SetupOperation
from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.launch import ExistingWork, LaunchChoice
from wade.models.linked_session import SessionTarget
from wade.models.recipe import Settings
from wade.models.stage import WorkflowStage


class Question(Settings):
    """A decision only the developer can supply. The ID ties an answer to this wording."""

    id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    kind: Literal["confirm", "text", "choose", "pick"]
    text: str
    details: str = ""  # The exact wording of an approval that `text` says in plain words.
    options: tuple[str, ...] = ()
    selected: tuple[int, ...] = ()
    optional: bool = False
    notes: tuple[str, ...] = ()


class Answer(Settings):
    question: str = Field(pattern=r"^[a-f0-9]{32}$")
    approved: bool
    text: str | None = Field(None, max_length=32_000)
    picks: tuple[int, ...] = ()

    def fits(self, question: Question) -> bool:
        """Reject an answer of the wrong shape before the waiting service can see it."""
        if self.question != question.id:
            return False
        valid = len(set(self.picks)) == len(self.picks) and all(
            0 <= pick < len(question.options) for pick in self.picks
        )
        if question.kind == "confirm":
            return self.text is None and not self.picks
        if not self.approved:
            return True  # Leaving a choice or a text field cancels it.
        if question.kind == "text":
            return not self.picks and (question.optional or bool((self.text or "").strip()))
        return self.text is None and valid and (question.kind == "pick" or len(self.picks) == 1)


class Fact(Settings):
    """One labelled line of a launch preview, shared by the CLI and the browser."""

    label: str
    value: str


class Choice(Settings):
    """One finding in the wording the developer read. A new reply changes its revision."""

    id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    resolve: bool = False  # WADE may close this thread after a verified fix.
    note: str | None = Field(None, min_length=1, max_length=4000)  # For the writer.


MOST_FINDINGS = 200


class FollowUp(Settings):
    """More work on a delivered PR, from its feedback or in the developer's own words."""

    head: str | None = None  # The commit on screen when these findings were chosen.
    findings: tuple[Choice, ...] = Field((), max_length=MOST_FINDINGS)
    text: str | None = Field(None, min_length=1, max_length=32_000)
    request_review: bool = False


class JobRequest(Settings):
    """Exact targets the server resolved from a button. Never paths from the browser."""

    kind: Literal[
        "start",
        "adopt",
        "resume",
        "ask",
        "review",
        "update",
        "ci",
        "merge",
        "cleanup",
        "feedback",
        "work",
        "session",
    ]
    registration: Registration
    task: TaskKey | None = None
    custom_id: str | None = None
    list_id: str | None = None
    run_id: str | None = None
    follow_up: FollowUp | None = None
    choice: LaunchChoice | None = None
    source: ExistingWork | None = None
    recipient: str | None = None  # The GitHub user who receives a parked question.
    accepted: str | None = None  # The digest of the plan on screen, for a start from its page.
    # A saved AI session to open again. Left out of other records, which an earlier build can read.
    session: SessionTarget | None = Field(None, exclude_if=lambda v: v is None)


class TaskOperation(Settings):
    """Create one task or edit its assignees. The material waits beside the job."""

    kind: Literal["task"] = "task"
    registration: Registration
    task: TaskKey | None = None
    custom_id: str | None = None
    list_id: str | None = None
    order: str = Field(pattern=r"^[a-f0-9]{64}$")  # The digest of that file.


class PlanOperation(Settings):
    """Start, continue or publish one plan. Its text waits in a private file beside the job."""

    kind: Literal["plan"] = "plan"
    registration: Registration
    order: str = Field(pattern=r"^[a-f0-9]{64}$")  # The digest of that file.
    task: TaskKey | None = None
    custom_id: str | None = None
    list_id: str | None = None
    plan_id: str | None = None
    updated: AwareDatetime | None = None  # The version of the plan on screen.


class JobTerminal(Settings):
    """The live child behind a private ticket, kept apart from this record."""

    id: str = Field(default_factory=lambda: uuid4().hex)
    pid: int = Field(gt=0)
    cwd: Path
    can_finish: bool  # Whether closing it early still leaves a usable result.


Request = (
    JobRequest
    | PlanOperation
    | TaskOperation
    | AskOperation
    | CalendarOperation
    | AddOperation
    | SetupOperation
)
LaunchStatus = Literal["pending", "declined"]
JobState = Literal["starting", "working", "waiting", "done", "failed", "stopped"]


class Job(BaseModel):
    """Written by its own process after the server creates it. Never proof of delivery."""

    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    created: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    updated: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    project: str  # A new checkout has no alias yet. It uses its folder name.
    label: str
    subject: str
    work: str = ""  # The page that shows this work.
    common: Path
    request: Request
    owner: int | None = Field(default=None, gt=0)
    state: JobState = "starting"
    launch: LaunchStatus | None = None  # Display only. A job may finish without starting a run.
    question: Question | None = None
    facts: tuple[Fact, ...] = ()
    stages: tuple[WorkflowStage, ...] = ()  # The same launch as a picture.
    sign_in: str | None = None  # Where the developer has to approve before it can go on.
    terminal: JobTerminal | None = None
    run_id: str | None = None
    plan_id: str | None = None
    adopted_pull: PullRequestKey | None = None
    created_task: TaskKey | None = None
    created_list: str | None = None  # Where a ClickUp task went.
    created_custom_id: str | None = None
    applied: bool = False  # The plan now holds the edit that this action carried.
    unfinished: bool = False  # It ended without an error, but its delivery or plan is still open.
    branch: str | None = None
    message: str = ""

    @property
    def ended(self) -> bool:
        return self.state in ("done", "failed", "stopped")
