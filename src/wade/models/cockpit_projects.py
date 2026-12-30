"""Projects on the page. They only choose what it shows, so a change needs no approval."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StrictBool, TypeAdapter

from wade.models.activity import Alias, Exclusions
from wade.models.config import Tracker
from wade.models.recipe import Settings
from wade.models.repo_groups import Color, GroupList

_ID = Field(pattern=r"^[a-f0-9]{12}$")


class ProjectPanel(GroupList):
    problem: str | None = None  # Then nobody knows what belongs to a project.
    saved: str | None = None  # The project that this request created or changed.


class ReadProjects(Settings):
    action: Literal["read"]


class SaveProject(Settings):
    """Only the differences. The form cannot see a member that is not registered right now."""

    action: Literal["save"]
    id: Annotated[str, _ID] | None = None  # None creates a project.
    name: str | None = Field(None, max_length=200)
    color: Color | None = None
    registered: str | None = None  # The repositories that the form showed.
    add: tuple[Alias, ...] = ()
    remove: tuple[Alias, ...] = ()


class DeleteProject(Settings):
    action: Literal["delete"]
    id: Annotated[str, _ID]


class FindRepositories(Settings):
    """Look beside the registered repositories, only when someone asks."""

    action: Literal["find"]


class LookAt(Settings):
    action: Literal["look"]
    path: str = Field(min_length=1, max_length=4096)


class Pick(Settings):
    root: Path
    alias: Alias  # As the page showed it.
    mark: str = Field(pattern=r"^[a-f0-9]{16}$")  # Which repository was in this folder then.


class AddRepositories(Settings):
    """The ticked ones. The action checks each again and asks once for all of them."""

    action: Literal["add"]
    repositories: tuple[Pick, ...] = Field(min_length=1, max_length=50)
    hooks: StrictBool
    chat_tasks: StrictBool = True
    project: Annotated[str, _ID] | None = None  # Where they go at the same time.


Request = Annotated[
    ReadProjects | SaveProject | DeleteProject | FindRepositories | LookAt | AddRepositories,
    Field(discriminator="action"),
]
REQUEST: TypeAdapter[Request] = TypeAdapter(Request)


class Candidate(Settings):
    """A repository on this computer that is not registered. WADE read none of its settings."""

    root: Path
    common: Path = Field(exclude=True)
    mark: str
    alias: Alias
    shown: str  # The folder in the way a person would write it.


class Discovery(Settings):
    found: tuple[Candidate, ...]
    looked: tuple[str, ...] = ()  # The folders it looked in.
    more: bool = False  # It stopped before the end.


class NewRepository(Settings):
    root: Path
    common_dir: Path
    alias: Alias
    mark: str


class RepositorySettings(Settings):
    origin: str | None
    tracker: Tracker | None
    exclude: Exclusions


class AddOperation(Settings):
    """Personal setup for several repositories. It belongs to none of them yet."""

    kind: Literal["add"] = "add"
    root: Path
    common_dir: Path
    repositories: tuple[NewRepository, ...] = Field(min_length=1)
    hooks: bool
    chat_tasks: bool
    project: str | None = None
    alias: None = None
