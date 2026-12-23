"""Browser requests for the local settings editor. Only the server chooses paths."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, JsonValue, StrictBool, TypeAdapter

from wade.models.activity import Alias, PersonalChange
from wade.models.config import ProviderID
from wade.models.oracle import OracleChoice, OracleSettings
from wade.models.preferences import Configuration, DirectoryQuery
from wade.models.project import StatusBoard
from wade.models.recipe import Recipes, Settings

ProjectKey = Alias | Literal["."]


class LocalProject(Settings):
    key: ProjectKey
    root: Path
    common: Path = Field(exclude=True)
    alias: Alias | None
    personal_tracker: ProviderID | None = None
    hooks: bool = True


class Workspace(Settings):
    projects: tuple[LocalProject, ...]
    activity: bool
    hooks: tuple[str, ...]
    skills: tuple[str, ...]


class Editor(Settings):
    config: Configuration
    confirmed: bool
    defaults: Recipes
    stages: dict[str, tuple[str, ...]]


class ListProjects(Settings):
    action: Literal["projects"]


class InspectOracle(Settings):
    action: Literal["oracle"]


class OraclePanel(Settings):
    settings: OracleSettings
    repo: Alias | None


class ChooseOracle(Settings):
    action: Literal["oracle-launch", "oracle-save"]
    choice: OracleChoice
    repo: Alias | None = None


class OracleOperation(Settings):
    id: str = Field(default_factory=lambda: uuid4().hex)
    choice: OracleChoice
    repo: Alias | None
    save: bool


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


class ApplySettings(Settings):
    action: Literal["apply"]
    project: ProjectKey
    key: str = Field(pattern=r"^[0-9a-f]{20}$")


class Register(Settings):
    action: Literal["register"]
    project: ProjectKey
    alias: Alias
    hooks: StrictBool
    use_project_tracker: StrictBool = False
    revision: str = Field(min_length=1)


Request = Annotated[
    ListProjects
    | InspectOracle
    | ChooseOracle
    | Inspect
    | LookupClickUp
    | LookupBoard
    | PreviewSettings
    | ApplySettings
    | Register,
    Field(discriminator="action"),
]
REQUEST = TypeAdapter[Request](Request)


class SetupOperation(Settings):
    """Only this server-produced record can be sent to the foreground terminal."""

    id: str = Field(default_factory=lambda: uuid4().hex)
    project: LocalProject
    arguments: tuple[str, ...]
    key: str | None = None
    change: PersonalChange | None = None
    revision: str | None = None


class StatusRequest(Settings):
    id: str
    action: Literal["apply", "snooze", "dismiss", "choices", "move"]
    status: str | None = Field(default=None, min_length=1)
