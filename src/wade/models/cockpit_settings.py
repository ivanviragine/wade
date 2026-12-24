"""Browser requests for the local settings editor. Only the server chooses paths."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import Field, JsonValue, StrictBool, TypeAdapter

from wade.models.activity import Alias
from wade.models.config import ProviderID
from wade.models.preferences import Configuration, DirectoryQuery, ToolChoices
from wade.models.project import StatusBoard
from wade.models.recipe import Name, Recipes, Settings
from wade.models.task import Complexity

ProjectKey = Alias | Literal["."]
PlanState = Literal["new", "accepted", "brief"]


class LocalProject(Settings):
    key: ProjectKey
    root: Path
    common: Path = Field(exclude=True)
    alias: Alias | None
    personal_tracker: ProviderID | None = None
    hooks: bool = True
    chat_tasks: bool = True


class Workspace(Settings):
    projects: tuple[LocalProject, ...]
    activity: bool
    hooks: tuple[str, ...]
    skills: tuple[str, ...]


class Editor(Settings):
    config: Configuration
    choices: dict[AIToolID, ToolChoices]
    branches: tuple[str, ...]
    profiles: tuple[str, ...]  # Comitia recipes. Magoo cannot list its own.
    confirmed: bool
    defaults: Recipes
    stages: dict[str, tuple[str, ...]]


class ListProjects(Settings):
    action: Literal["projects"]


class Inspect(Settings):
    action: Literal["inspect"]
    project: ProjectKey


class LookupClickUp(Settings):
    action: Literal["clickup"]
    project: ProjectKey
    query: DirectoryQuery


class LookupBoard(Settings):
    action: Literal["board"]
    project: ProjectKey
    board: StatusBoard


class PreviewSettings(Settings):
    action: Literal["preview"]
    project: ProjectKey
    revision: str = Field(min_length=1)
    patch: dict[str, JsonValue]


class Draft(Settings):
    """The unsaved settings on the page. A reply never stores or approves them."""

    project: ProjectKey
    revision: str = Field(min_length=1)
    patch: dict[str, JsonValue]


class DrawRecipe(Draft):
    action: Literal["recipe"]
    recipe: Name
    complexity: Complexity | None = None
    plan: PlanState = "new"


class CopyRecipe(Draft):
    action: Literal["copy_recipe"]
    source: Name


class TryTask(Draft):
    action: Literal["try_task"]
    recipe: Name
    task: str = Field(min_length=1, max_length=200)
    use_brief: StrictBool = False


class ApplySettings(Settings):
    action: Literal["apply"]
    project: ProjectKey
    key: str = Field(pattern=r"^[0-9a-f]{20}$")


class Register(Settings):
    action: Literal["register"]
    project: ProjectKey
    alias: Alias
    hooks: StrictBool
    chat_tasks: StrictBool | None = None
    use_project_tracker: StrictBool = False
    revision: str = Field(min_length=1)


Request = Annotated[
    ListProjects
    | Inspect
    | LookupClickUp
    | LookupBoard
    | PreviewSettings
    | DrawRecipe
    | CopyRecipe
    | TryTask
    | ApplySettings
    | Register,
    Field(discriminator="action"),
]
REQUEST = TypeAdapter[Request](Request)


class SetupOperation(Settings):
    """A checked request, bound by the server to one checkout. Approval comes later."""

    root: Path
    common_dir: Path
    alias: Alias | None
    request: ApplySettings | Register


class StatusRequest(Settings):
    id: str
    action: Literal["apply", "snooze", "dismiss", "choices", "move"]
    status: str | None = Field(default=None, min_length=1)
