"""Durable facts about one delivery, independent of agent sessions and terminals."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from crossby.models.usage_history import RunUsage
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from wade.models.continuity import PullRequestKey
from wade.models.recipe import Participant, Preview, Settings

Phase = Literal["preparing", "writing", "closing", "decision", "parked", "published"]
Stage = Literal["writer", "planner", "plan_review", "implementation_review", "docs", "pr_review"]


class Authorization(Settings):
    """What the operator agreed to, including the exact inputs for a later question."""

    action: str
    evidence: str
    description: str
    at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))


class Decision(Settings):
    question: Authorization
    approved: bool


class Submission(Settings):
    """A writer can describe a correction or dispute, never approve it."""

    ticket: str
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    explanation: str = Field(default="", max_length=16000)


class Reply(Settings):
    kind: Literal["progress", "repair", "decision", "parked", "published"]
    message: str
    question: Authorization | None = None


class Finding(Settings):
    description: str
    paths: tuple[str, ...]
    blocking: bool


class Assessment(Settings):
    """Required fields also define the JSON contract sent to the reviewer."""

    summary: str
    findings: tuple[Finding, ...]
    docs: Literal["updated", "not_needed", "missing", "not_applicable"]
    docs_reason: str
    docs_paths: tuple[str, ...]
    risks: tuple[str, ...]


class Attempt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(default_factory=lambda: "wade:" + uuid4().hex)
    started: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    finished: AwareDatetime | None = None
    stage: Stage
    participant: Participant
    material: str
    round: int = 0
    focused: bool = False
    outcome: Literal[
        "running", "succeeded", "failed", "cancelled", "timed_out", "invalid_output"
    ] = "running"
    assessment: Assessment | None = None
    usage: RunUsage | None = None


class PublishedReview(Settings):
    """One published PR has one shared budget across follow-ups and local clones."""

    pr: PullRequestKey
    limit: int = Field(ge=0)
    reviewers: tuple[str, ...] = ()
    bots: tuple[str, ...] = ()
    heads: tuple[str, ...] = ()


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
    origin: str
    repository: str | None
    branch: str
    start: str
    preview: Preview
    methods: dict[str, str]
    pr: PullRequestKey | None = None
    phase: Phase = "preparing"
    controller: int | None = Field(default=None, gt=0)
    writer: int | None = Field(default=None, gt=0)
    prepared: bool = False
    setup_completed: int = 0
    setup_in_progress: bool = False
    next_action: str | None = None
    approvals: list[Authorization] = []
    attempts: list[Attempt] = []
    repairs: int = 0
    ticket: str = Field(default_factory=lambda: uuid4().hex)
    submission: Submission | None = None
    reply: Reply | None = None
    fingerprint: str | None = None
    reply_fingerprint: str | None = None
