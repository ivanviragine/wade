"""What Today points out by itself. It selects nothing, and approves and starts nothing."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field

from wade.models.heads_up import CheckStatus, HeadsUp
from wade.models.recipe import Settings


class Tip(Settings):
    """One checked fact and the page where someone can act on it."""

    key: str  # Dismisses this tip. It names no work, because it stays on this computer.
    kind: Literal["quiet", "unblocked", "overlap", "cleanup"]
    projects: tuple[str, ...]
    title: str
    text: str
    label: str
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
        "paused",
        "failed",
        "unblocked",
    ]
    at: AwareDatetime
    projects: tuple[str, ...]
    title: str
    text: str
    work: str | None = None
    job: str | None = None


class Away(Settings):
    left: AwareDatetime
    events: tuple[Happened, ...]  # Newest first.


class Brief(Settings):
    tips: tuple[Tip, ...] = ()  # Best first. The page shows a few of them.
    away: Away | None = None
    heads_up: tuple[HeadsUp, ...] = ()  # Newest first.
    check: CheckStatus | None = None  # None where this page cannot run one.


class BriefRequest(Settings):
    dismiss: str | None = Field(None, pattern=r"^[a-f0-9]{16}$")
    read: bool = False  # Someone is done with what happened while they were away.


class Visit(Settings):
    looked: AwareDatetime  # The last time that someone looked at a page.
    left: AwareDatetime | None = None  # Their last absence, until they are done with it.
    back: AwareDatetime | None = None


class Visits(Settings):
    """Only times and dismissed keys, so an exclusion has nothing to remove here."""

    pages: dict[str, Visit] = Field(default_factory=dict)  # By repository, "" for all of them.
    dismissed: tuple[str, ...] = ()  # Oldest first.
