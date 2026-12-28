"""Projects as the developer sees them: named groups of registered repositories.

Elsewhere in the code and in saved JSON, `project` is an older name for one repository.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import AfterValidator, Field, model_validator

from wade.models.activity import Alias
from wade.models.recipe import Settings

Color = Literal["blue", "violet", "teal", "amber", "rose", "lime"]
COLORS: tuple[Color, ...] = get_args(Color)
UNGROUPED = "none"
# What the views call a choice that is not a project.
RESERVED = frozenset({UNGROUPED, "no project", "all", "all repositories"})
_ID = r"^[a-f0-9]{12}$"
_REFERENCE = r"^([a-f0-9]{12}|none)\.[a-f0-9]{8}$"


def _name(value: str) -> str:
    value = " ".join(value.split())
    if not value or len(value) > 60 or not value.isprintable() or value.startswith("-"):
        raise ValueError("Use a name of up to 60 characters that does not start with a dash.")
    if re.match(_ID, value.casefold()):
        # A saved ID must stop working with its project. It can never select another one by name.
        raise ValueError("Use a name that does not look like the ID of a project.")
    if value.casefold() in RESERVED:
        raise ValueError(f"WADE uses the name {value!r} itself. Choose another one.")
    return value


def _once(paths: tuple[Path, ...]) -> tuple[Path, ...]:
    return tuple(dict.fromkeys(paths))


Name = Annotated[str, AfterValidator(_name)]
# An ID, or no project, for a page. The mark after it asks for exactly the repositories that it
# had then, so a request without one is refused.
Key = Annotated[str, Field(pattern=_REFERENCE)]


class Group(Settings):
    """Membership only. A project never carries settings, a tracker or a permission."""

    id: str = Field(pattern=_ID)  # Stays when the name changes.
    name: Name
    color: Color
    # Git directories, because an alias can change. Someone can edit the file and repeat one.
    repositories: Annotated[tuple[Path, ...], AfterValidator(_once)] = ()


class Groups(Settings):
    projects: tuple[Group, ...] = ()

    @model_validator(mode="after")
    def distinct(self) -> Groups:
        for used in ([g.id for g in self.projects], [g.name.casefold() for g in self.projects]):
            if len(set(used)) != len(used):
                raise ValueError("Each project needs its own name.")
        return self


class GroupView(Settings):
    """One project with the aliases that its repositories have now."""

    id: str
    name: str
    color: Color
    repositories: tuple[Alias, ...]
    mark: str = ""


class GroupList(Settings):
    projects: tuple[GroupView, ...] = ()
    ungrouped: tuple[Alias, ...] = ()
    ungrouped_mark: str = ""
    registered: str = ""  # The mark of every repository.


class Scope(Settings):
    """What one view covers. Without either field, every registered repository."""

    repo: str | None = None  # An alias, or `.` for this checkout.
    project: str | None = None  # The name or ID of a project, or `none`. The ID can have a mark.

    @model_validator(mode="after")
    def single(self) -> Scope:
        if self.repo is not None and self.project is not None:
            raise ValueError("Choose a project or a repository, not both.")
        return self
