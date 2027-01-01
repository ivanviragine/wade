"""Browser requests for the local settings editor. Only the server chooses paths."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import Field, JsonValue, SecretStr, StrictBool, TypeAdapter

from wade.models.activity import Alias
from wade.models.ask import AskChoice
from wade.models.comitia import RecipeInfo as ComitiaRecipe
from wade.models.config import ProviderID
from wade.models.defaults import Defaults, Layers, Scope
from wade.models.magoo import RecipeInfo
from wade.models.preferences import Configuration, DirectoryQuery, ToolChoices
from wade.models.project import StatusBoard
from wade.models.recipe import Name, Recipes, Settings
from wade.models.stage import WorkflowStage
from wade.models.task import Complexity

ProjectKey = Alias | Literal["."]
PlanState = Literal["new", "accepted", "brief"]


class LocalProject(Settings):
    key: ProjectKey
    root: Path
    common: Path = Field(exclude=True)
    alias: Alias | None
    mark: str | None = None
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
    layers: Layers
    repository: str | None = None
    choices: dict[AIToolID, ToolChoices]
    branches: tuple[str, ...]
    profiles: tuple[str, ...]  # Comitia recipes
    comitia_recipes: tuple[ComitiaRecipe, ...] = ()
    magoo_recipes: tuple[RecipeInfo, ...] = ()
    confirmed: bool
    defaults: Recipes
    outline: tuple[WorkflowStage, ...]
    stages: dict[str, tuple[str, ...]]


class ListProjects(Settings):
    action: Literal["projects"]


class Selection(Settings):
    project: ProjectKey
    mark: str | None = Field(None, exclude=True)  # The job already binds the checkout identity.


class SetupHint(Settings):
    action: Literal["setup_hint"]


class SetupSuggestion(Settings):
    project: ProjectKey | None = None
    mark: str | None = None
    name: str | None = None
    preferred: AskChoice | None = None
    terminal: bool = False
    revision: str | None = None
    choices: dict[AIToolID, ToolChoices] = Field(default_factory=dict)


class GuideSetup(Selection):
    action: Literal["guide"]
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    choice: AskChoice


class SaveDefaults(Selection):
    action: Literal["save_defaults"]
    scope: Scope
    values: Defaults
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class CheckPrerequisites(Selection):
    action: Literal["prerequisites"]
    tool: AIToolID | None = None


class PrerequisiteReport(Settings):
    summary: str


class CheckGitHub(Selection):
    action: Literal["check_github"]
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class GitHubAccess(Settings):
    state: Literal["ready", "missing", "auth", "origin", "access", "timeout", "failed"]
    message: str


class Inspect(Selection):
    action: Literal["inspect"]


class LookupClickUp(Selection):
    action: Literal["clickup"]
    query: DirectoryQuery
    token: SecretStr | None = Field(None, exclude=True, repr=False, min_length=1, max_length=4096)


class LookupBoard(Selection):
    action: Literal["board"]
    board: StatusBoard


class PreviewSettings(Selection):
    action: Literal["preview"]
    revision: str = Field(min_length=1)
    patch: dict[str, JsonValue]


class Draft(Selection):
    """The unsaved settings on the page. A reply never stores or approves them."""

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


class ApplySettings(Selection):
    action: Literal["apply"]
    key: str = Field(pattern=r"^[0-9a-f]{20}$")


class Register(Selection):
    action: Literal["register"]
    alias: Alias
    hooks: StrictBool
    chat_tasks: StrictBool | None = None
    use_project_tracker: StrictBool = False
    revision: str = Field(min_length=1)


Request = Annotated[
    ListProjects
    | Inspect
    | SaveDefaults
    | CheckGitHub
    | CheckPrerequisites
    | SetupHint
    | GuideSetup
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
    request: ApplySettings | Register | GuideSetup | SaveDefaults


class StatusRequest(Settings):
    id: str
    action: Literal["apply", "snooze", "dismiss", "choices", "move"]
    status: str | None = Field(default=None, min_length=1)
