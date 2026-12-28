"""The WADE check. The developer picks how often it runs and what it looks at."""

from __future__ import annotations

from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import AwareDatetime, Field, TypeAdapter

from wade.models.ask import AskChoice
from wade.models.reading import Advice
from wade.models.recipe import Settings

Topic = Literal["ci", "reviews", "merge", "agents", "tasks"]
_PROJECT = r"^([a-f0-9]{12}|none)$"


Minutes = Literal[15, 30, 60, 120, 240]


class CheckChoice(Settings):
    every: Minutes | None = None  # None turns it off.
    topics: tuple[Topic, ...] = Field(("ci", "reviews", "merge", "agents", "tasks"), min_length=1)
    wish: str = Field("", max_length=300)  # What else to look for, in the developer's own words.
    logs: bool = False  # Whether the assistant also gets the output of failed checks.
    # A project by its ID, or "none" for the repositories without one. Never the page's own view.
    project: str | None = Field(None, pattern=_PROJECT)

    @property
    def explains(self) -> bool:
        """Someone who stopped watching CI does not want its output sent either."""
        return self.logs and "ci" in self.topics


class CheckChange(Settings):
    """Only what the developer just changed. Another tab can have changed the rest."""

    every: Minutes | None = None
    topics: tuple[Topic, ...] = Field((), min_length=1)
    wish: str = Field("", max_length=300)
    logs: bool = False
    project: str | None = Field(None, pattern=_PROJECT)


class CheckRecord(Settings):
    """Digests and times only. A heads-up itself is never saved."""

    choice: CheckChoice = CheckChoice()
    started: AwareDatetime | None = None
    told: tuple[str, ...] = ()  # Oldest first.


class ReadCheck(Settings):
    action: Literal["read"]


class SaveCheck(Settings):
    action: Literal["save"]
    change: CheckChange
    expected: CheckChoice
    assistant: AskChoice | None = None


class RunCheck(Settings):
    action: Literal["run"]
    choice: CheckChoice
    assistant: AskChoice | None
    scope: str | None = Field(pattern=r"^[a-f0-9]{8}$")


Request = Annotated[ReadCheck | SaveCheck | RunCheck, Field(discriminator="action")]
REQUEST: TypeAdapter[Request] = TypeAdapter(Request)


class Fix(Settings):
    cause: str
    instruction: str


class Note(Settings):
    """All fields are required for native structured output."""

    subject: int  # The number of one of the subjects that WADE sent.
    title: str
    text: str
    notify: bool
    fix: Fix | None  # Only about failed checks that WADE sent with this subject.


class Answer(Settings):
    heads_up: Note | None  # Silence is the usual answer.


class Subject(Settings):
    """One piece of work with what WADE itself found out about it."""

    key: str  # A digest of all that the assistant gets about it. A change makes it news again.
    projects: tuple[str, ...]
    places: tuple[str, ...] | None  # Every repository whose own view shows it. None is all.
    marks: dict[str, str] = Field(default_factory=dict, exclude=True)
    together: bool = False  # Its facts come from several of them, so a view needs them all.
    title: str
    facts: tuple[str, ...]
    details: dict[str, str | int]  # Context for the assistant. The page already shows it.
    label: str
    pull_coverage: tuple[tuple[str, ...], ...] = Field((), exclude=True)
    task_coverage: tuple[str, str | None] | None = Field(None, exclude=True)
    work: str | None = None
    job: str | None = None
    runs: tuple[str, ...] = ()  # The failed checks, for someone who wants to know why.


class HeadsUp(Settings):
    """An assistant's opinion beside the facts it is about."""

    key: str
    mark: str = Field(exclude=True)  # What it was about.
    at: AwareDatetime
    by: AIToolID
    projects: tuple[str, ...] | None
    marks: dict[str, str] = Field(default_factory=dict)
    together: bool = False  # Shown only where all of them are in view.
    title: str
    text: str
    about: str
    facts: tuple[str, ...]
    label: str
    work: str | None = None
    job: str | None = None
    advice: Advice | None = None


class CheckStatus(Settings):
    every: int | None = None
    at: AwareDatetime | None = None  # When the last check ended.
    note: str = ""  # Why there is nothing new.
    running: bool = False


class CheckPanel(Settings):
    choice: CheckChoice
    status: CheckStatus
    tool: AIToolID | None  # Who runs it. None comes with a problem to solve first.
    assistant: str
    assistant_choice: AskChoice | None = None
    scope: str | None = None
    problem: str = ""
    schedule_here: bool = True
    desktop: bool  # Whether this computer can show a notification outside the page.
