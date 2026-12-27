"""Projects on the page. They only choose what it shows, so a change needs no approval."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from wade.models.activity import Alias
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


REQUEST: TypeAdapter[ReadProjects | SaveProject | DeleteProject] = TypeAdapter(
    Annotated[ReadProjects | SaveProject | DeleteProject, Field(discriminator="action")]
)
