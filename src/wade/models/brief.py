"""What Today points out by itself. It selects nothing, and approves and starts nothing."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, BeforeValidator, Field

from wade.models.activity import Alias
from wade.models.heads_up import CheckStatus, HeadsUp
from wade.models.recipe import Settings


class Tip(Settings):
    """One checked fact and the page where someone can act on it."""

    key: str  # Dismisses this tip. It names no work, because it stays on this computer.
    kind: Literal["quiet", "unblocked", "overlap", "cleanup"]
    projects: tuple[str, ...] | None  # None for a conversation about every repository.
    marks: dict[str, str] = Field(default_factory=dict)
    title: str
    text: str
    label: str
    # It also needs one of these in view. Two clones can each exclude the other one's PR.
    also: tuple[str, ...] = ()
    at: AwareDatetime | None = None
    work: str | None = None  # The card to open, or
    job: str | None = None  # the running action.


class Happened(Settings):
    kind: Literal[
        "merged",
        "closed",
        "opened",
        "approved",
        "changes",
        "commented",
        "finished",
        "declined",
        "paused",
        "failed",
        "unblocked",
    ]
    at: AwareDatetime
    projects: tuple[str, ...] | None
    marks: dict[str, str] = Field(default_factory=dict)
    title: str
    text: str
    work: str | None = None
    job: str | None = None


class Away(Settings):
    left: AwareDatetime
    events: tuple[Happened, ...]  # Newest first.


class Brief(Settings):
    registered: str = ""
    tips: tuple[Tip, ...] = ()  # Best first. The page shows a few of them.
    away: Away | None = None
    heads_up: tuple[HeadsUp, ...] = ()  # Newest first.
    check: CheckStatus | None = None  # None where this page cannot run one.


class BriefRequest(Settings):
    dismiss: str | None = Field(None, pattern=r"^[a-f0-9]{16}$")
    read: AwareDatetime | None = None  # The start of the absence shown on the page.
    projects: tuple[Alias, ...] | None = None  # The ones on the page. None is all of them.
    marks: dict[Alias, str] | None = None
    registered: str | None = None  # Registry shown by an unrestricted view.


def _alone(value: object) -> object:
    return (value,) if isinstance(value, str) else value  # An earlier WADE saved a flat list.


_Shown = Annotated[tuple[Alias, ...], BeforeValidator(_alone)]


class Visit(Settings):
    looked: AwareDatetime  # The last time that someone looked at a page.
    left: AwareDatetime | None = None  # Their last absence, until they are done with it.
    back: AwareDatetime | None = None
    # The repositories that were on screen together at each "Got it" of this absence.
    read_projects: tuple[_Shown, ...] = ()
    read_marks: tuple[tuple[str, ...], ...] = ()


class Visits(Settings):
    """Only times, repository aliases and dismissed keys. No work content."""

    pages: dict[str, Visit] = Field(default_factory=dict)  # By repository, "" for all of them.
    dismissed: tuple[str, ...] = ()  # Oldest first.
