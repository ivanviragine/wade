"""Browser requests and views for starting work. The page sees no internal launch record."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, TypeAdapter

from wade.models.activity import Alias, Registration
from wade.models.cockpit_ask import AskOperation
from wade.models.cockpit_calendar import CalendarOperation
from wade.models.cockpit_projects import AddOperation
from wade.models.continuity import TaskKey
from wade.models.job import Fact, JobRequest, PlanOperation, TaskOperation
from wade.models.launch import LaunchChoice
from wade.models.recipe import Settings
from wade.models.run import StatusAction
from wade.models.stage import WorkflowStage


class Selected(Settings):
    """One exact task the server showed. It stays on the server, behind an ID."""

    project: Registration
    key: TaskKey
    custom_id: str | None
    list_id: str | None
    subject: str
    work: str  # The address of its page in Today.
    base: str | None = None
    plan: str | None = None  # The plan whose page offered it.
    plan_updated: AwareDatetime | None = None
    accepted: str | None = None  # The digest of its part in that plan.


class Ready(Settings):
    """A checked request, for a job or for the developer's own terminal."""

    request: (
        PlanOperation | JobRequest | TaskOperation | AskOperation | CalendarOperation | AddOperation
    )
    material: str | None = Field(None, repr=False)  # Saved beside the job. The digest names it.
    label: str
    subject: str
    work: str = ""
    command: str  # Empty when a command cannot carry the developer's text.
    first: str = ""  # What to know before running that command.


class ReadLaunch(Settings):
    action: Literal["options"]
    target: str
    recipe: str | None = Field(None, min_length=1)
    use_brief: bool = False


class StartTask(Settings):
    action: Literal["start"]
    target: str
    choice: LaunchChoice = LaunchChoice()


class Adoption(Settings):
    """Existing work and what it should deliver. No task and no title follow the local link."""

    target: str
    task: str | None = Field(None, min_length=1, max_length=200)
    title: str | None = Field(None, min_length=1, max_length=200)


class ReadAdoption(Adoption):
    action: Literal["adoption"]
    recipe: str | None = Field(None, min_length=1)
    use_brief: bool = False


class StartAdoption(Adoption):
    action: Literal["adopt"]
    seen: str = Field(pattern=r"^[a-f0-9]{64}$")
    choice: LaunchChoice = LaunchChoice()


class ReadChanges(Adoption):
    """Every line of what the page offers to deliver."""

    action: Literal["changes"]
    seen: str = Field(pattern=r"^[a-f0-9]{64}$")
    recipe: str | None = Field(None, min_length=1)
    use_brief: bool = False


LaunchRequest = Annotated[
    ReadLaunch | StartTask | ReadAdoption | ReadChanges | StartAdoption,
    Field(discriminator="action"),
]
LAUNCH = TypeAdapter[LaunchRequest](LaunchRequest)


class Move(Settings):
    action: StatusAction
    text: str
    automatic: bool  # The project's own rule selects this one.


class LaunchView(Settings):
    """Everything to decide before a launch. The job shows its own final facts again."""

    recipe: str
    recipes: tuple[str, ...]
    use_brief: bool
    may_skip_plan: bool
    moves: tuple[Move, ...]
    reviewers: str
    warnings: tuple[str, ...]
    stages: tuple[WorkflowStage, ...]
    facts: tuple[Fact, ...]


class NewTask(Settings):
    destination: str
    title: str
    body: str


class AdoptionHelp(Settings):
    """Another task or recipe can make this work deliverable, so keep both within reach."""

    problem: str
    recipes: tuple[str, ...]


class Listed(Settings):
    """The start of a long list. The page says how many entries it leaves out."""

    total: int
    shown: tuple[str, ...]


class AdoptionView(Settings):
    seen: str
    project: Alias
    branch: str | None
    head: str
    base: str
    pr: str | None  # Its address on GitHub.
    published_only: bool  # Uses the PR alone. Edits in the local checkout stay out.
    commits: Listed
    paths: Listed
    uncommitted: Listed
    stat: str
    task: str | None
    proposed: NewTask | None
    launch: LaunchView
