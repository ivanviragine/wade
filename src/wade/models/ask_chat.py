"""One browser turn. Only the developer can turn a suggestion into an action."""

from __future__ import annotations

from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from crossby.models.usage import UsageStatus
from pydantic import AwareDatetime, Field, TypeAdapter

from wade.models.activity import Alias
from wade.models.ask import AskChoice
from wade.models.config import ProviderID
from wade.models.defaults import Starter
from wade.models.recipe import Settings
from wade.models.task import Complexity


class Exchange(Settings):
    question: str = Field(max_length=8000)
    answer: str = Field(max_length=16000)


Step = Literal["tracker", "statuses", "project", "models", "recipes", "review"]


class SetupTurn(Settings):
    """Only bounded observations from the draft, never a settings patch or tracker response."""

    action: Literal["setup"]
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    choice: AskChoice
    project: Alias | Literal["."]
    mark: str | None = None
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    step: Step
    tracker: ProviderID
    checks: bool
    statuses: bool
    delivery_tool: AIToolID | None = None
    required_reviews: tuple[Literal["plan_review", "implementation_review", "pr_review"], ...] = (
        Field((), max_length=3)
    )
    has_reviewer: bool = False
    connected_list: bool
    board: bool
    github_access: (
        Literal["ready", "auth", "origin", "access", "missing", "timeout", "failed"] | None
    ) = None
    question: str = Field(min_length=1, max_length=4000)
    history: tuple[Exchange, ...] = Field((), max_length=8)


class SetupReply(Settings):
    answer: str
    step: Step | None
    tracker: ProviderID | None
    complexity: Complexity | None
    recipe: Starter | None


class Stop(Settings):
    action: Literal["stop"]
    id: str = Field(pattern=r"^[a-f0-9]{32}$")


class Limit(Settings):
    name: str
    used_percent: float
    resets_at: AwareDatetime | None


class ToolLimits(Settings):
    """One signed-in account. No limits means that its usage is unknown, not that it is free."""

    tool: AIToolID
    name: str
    status: UsageStatus
    limits: tuple[Limit, ...]


class Busy(Settings):
    """The same private page in a second tab may stop only this turn."""

    busy: str


REQUEST = TypeAdapter(Annotated[SetupTurn | Stop, Field(discriminator="action")])
