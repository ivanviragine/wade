"""Views and selections for one local cockpit. A selection never grants approval."""

from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, Field

from wade.models.activity import Alias
from wade.models.availability import Availability, Quota
from wade.models.continuity import Recovery
from wade.models.daily import Action, Standup, Work
from wade.models.outcomes import Counts, Review
from wade.models.recipe import Settings


class Control(Settings):
    """The server chooses a target. This ID selects it, without conveying approval."""

    id: str = Field(default_factory=lambda: uuid4().hex)
    kind: Literal["start", "link", "task", "pr", "resume", "status", "terminal"]
    label: str
    project: Alias
    row: int | None = None


class Click(Settings):
    id: str
    task_id: str | None = Field(None, min_length=1)


class Operation(Settings):
    control: Control
    work: Work
    task_id: str | None


class Outcome(Settings):
    message: str
    command: str | None = None
    recovery: Recovery | None = None
    running: bool = False
    terminal_url: str | None = Field(None, repr=False)


class Card(Settings):
    work: Work
    subject: str
    action: Action | None
    earlier_merge: bool = False
    feedback: tuple[str, ...]
    controls: tuple[Control, ...]


class Overview(Settings):
    day: date
    refreshed: AwareDatetime
    offline: bool
    cards: tuple[Card, ...]
    standup: Standup
    availability: Availability
    quota: Quota | None


class ReportRequest(Settings):
    project: Alias


class Report(Settings):
    project: Alias
    at: AwareDatetime
    totals: Counts
    reviews: dict[str, tuple[Review, ...]]
    gaps: tuple[str, ...]
