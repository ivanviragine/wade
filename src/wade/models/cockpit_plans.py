"""Browser requests and views for plans. Only the server resolves a project, task or plan."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StrictBool, TypeAdapter

from wade.models.activity import Alias
from wade.models.job import JobRequest, PlanOperation
from wade.models.planning import PlanOrder
from wade.models.recipe import Settings
from wade.models.task import Complexity

PlanID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
PlanState = Literal["planning", "blocked", "ready", "publishing", "published"]
PlanAction = Literal["continue", "revise", "publish"]


class ListPlans(Settings):
    action: Literal["list"]


class ReadPlan(Settings):
    action: Literal["read"]
    project: Alias
    plan: PlanID


class ReadForm(Settings):
    action: Literal["form"]
    project: Alias
    task: str | None = None  # The control that offered to plan this task.


class StartPlan(Settings):
    action: Literal["start"]
    project: Alias
    task: str | None = None
    brief: str = Field("", max_length=64_000)
    base: str | None = Field(None, min_length=1)
    recipe: str | None = Field(None, min_length=1)
    options: tuple[str, ...] = Field((), max_length=10)
    text: str | None = Field(None, min_length=1)  # The developer's own plan.
    publish: StrictBool = False
    drafts: StrictBool = False


class Change(Settings):
    project: Alias
    plan: PlanID
    updated: AwareDatetime  # The version on screen.


class ContinuePlan(Change):
    action: Literal["continue"]


class MemberEdit(Settings):
    filename: str
    markdown: str = Field(min_length=1)
    complexity: Complexity | None = None  # Only a changed estimate.


class RevisePlan(Change):
    """Every member on screen, or a first plan when there is none yet."""

    action: Literal["revise"]
    members: tuple[MemberEdit, ...] = Field((), max_length=50)
    text: str | None = Field(None, min_length=1)
    note: str = Field("", max_length=16_000)


class PublishPlan(Change):
    action: Literal["publish"]
    drafts: StrictBool = False


class StartMember(Change):
    """Implement one accepted member of a plan."""

    action: Literal["implement"]
    filename: str


Request = Annotated[
    ListPlans
    | ReadPlan
    | ReadForm
    | StartPlan
    | ContinuePlan
    | RevisePlan
    | PublishPlan
    | StartMember,
    Field(discriminator="action"),
]
REQUEST = TypeAdapter[Request](Request)


class PlanLaunch(Settings):
    """A checked request, ready for a job or for the developer's own terminal."""

    request: PlanOperation | JobRequest
    order: PlanOrder | None
    label: str
    subject: str
    work: str = ""
    command: str  # Empty when a command cannot carry the developer's text.
    note: str = ""  # What differs when that command runs.


class PlanRow(Settings):
    project: Alias
    id: str
    title: str | None  # None until the tracker confirms that your filters allow it.
    updated: AwareDatetime
    state: PlanState
    tasks: int


class PlanList(Settings):
    plans: tuple[PlanRow, ...]
    projects: tuple[Alias, ...]


class PlanningRecipe(Settings):
    name: str
    planner: str
    review: str


class PlanForm(Settings):
    project: Alias
    task: str | None
    base: str
    tracker: str
    recipe: str | None  # What WADE picks. For a task, its complexity decides later.
    recipes: tuple[PlanningRecipe, ...]
    comitia: bool
    drafts: bool


class PlanTask(Settings):
    """One proposed task and what became of it."""

    filename: str
    title: str
    complexity: Complexity
    base: str
    depends_on: tuple[str, ...]
    markdown: str
    task: str | None = None
    draft: str | None = None
    after: tuple[str, ...] = ()  # Prerequisites to close before starting this one.
    startable: bool = False


class PlanPage(Settings):
    project: Alias
    id: str
    updated: AwareDatetime
    title: str
    state: PlanState
    brief: str
    base: str
    recipe: str
    review: str
    feedback: str
    note: str
    approach: str | None
    checkout: str
    tasks: tuple[PlanTask, ...]
    history: tuple[str, ...]
    discussion: tuple[str, ...]
    offers: tuple[PlanAction, ...]
    drafts: bool  # Whether draft PRs are possible, or were already approved.
    delivery: bool  # Part of a delivery. Its own page continues it.
