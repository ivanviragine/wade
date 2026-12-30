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
from wade.models.repo_groups import Key
from wade.models.task import Complexity
from wade.models.task_creation import TaskContents


class Page(Settings):
    """A hint about the visible page. No URL, terminal output or form contents."""

    name: str = Field(max_length=64)
    project: Alias | None = None
    subject: str | None = Field(None, max_length=350)
    task: str | None = Field(None, max_length=200)
    pr: int | None = Field(None, gt=0)
    project_tracker: bool = False
    work: tuple[Annotated[str, Field(pattern=r"^[a-f0-9]{16}$")], ...] = Field((), max_length=16)
    checkout: str | None = Field(None, pattern=r"^[a-f0-9]{16}$")


class Exchange(Settings):
    question: str = Field(max_length=8000)
    answer: str = Field(max_length=16000)


class Draft(TaskContents):
    # The developer can ask for a title having entered only a description.
    title: str = Field(max_length=256)
    project: Alias | Literal["@wade"] | None


class Turn(Settings):
    action: Literal["send"]
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    choice: AskChoice
    repo: Alias | None = None
    mark: str | None = None  # Which repositories an alias or All repositories read.
    group: Key | None = None  # A project instead, or the repositories without one.
    page: Page
    question: str = Field(min_length=1, max_length=8000)
    history: tuple[Exchange, ...] = Field((), max_length=8)
    draft: Draft | None = None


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


class RecipeTools(Settings):
    """Who does the work when a task starts with this recipe."""

    writer: AIToolID
    planner: AIToolID | None
    reviewer: AIToolID | None
    plan_reviewer: AIToolID | None = None
    compares: tuple[AIToolID, ...] | None = None  # Both write a version before the writer starts.
    test_writer: AIToolID | None = None
    docs_writer: AIToolID | None = None  # Only when a review finds missing documentation.


class Busy(Settings):
    """The same private page in a second tab may stop only this turn."""

    busy: str


REQUEST = TypeAdapter(Annotated[Turn | SetupTurn | Stop, Field(discriminator="action")])


class Suggestion(Settings):
    """All response fields are required for native structured output."""

    project: str | None
    title: str
    body: str
    labels: tuple[str, ...]


class Lookup(Settings):
    project: str
    task: str | None  # None requests the open queue.


class Response(Settings):
    answer: str
    draft: Suggestion | None
    lookup: Lookup | None
    references: tuple[int, ...]


class FileQuery(Settings):
    kind: Literal["list", "search", "read", "diff"]
    value: str  # Path prefix, literal text, or exact relative path.
    start: int  # First file (list/search) or byte (read/diff), starting at one.


class Inspection(Response):
    files: tuple[FileQuery, ...]


class Reference(Settings):
    project: str
    subject: str
    work: str


class Reply(Settings):
    answer: str
    draft: Draft | None
    references: tuple[Reference, ...]
