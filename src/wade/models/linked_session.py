"""The AI sessions behind one checkout. Identity and time only, never what was said."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import AwareDatetime, Field, TypeAdapter

from wade.models.activity import Alias
from wade.models.recipe import Settings

# It becomes an argument of the tool, so it can never look like an option.
SessionId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")]


class SessionTarget(Settings):
    """One saved session and the folder that its tool knows it by."""

    tool: AIToolID
    id: SessionId
    folder: Path
    branch: str | None


class LinkedSession(Settings):
    tool: AIToolID
    id: SessionId
    stage: str | None  # What WADE started it for. None when someone opened it by hand.
    started: AwareDatetime
    folder: str
    command: str | None  # None when the tool cannot continue a session by its ID.
    opens: bool  # Whether this computer can run that command.


class Sessions(Settings):
    found: tuple[LinkedSession, ...]  # Newest first.
    more: int
    unread: tuple[AIToolID, ...]


class _Checkout(Settings):
    """A checkout that WADE listed itself. The browser only points at it."""

    project: Alias
    folder: str = Field(min_length=1, max_length=4096)
    branch: str | None = None


class ReadSessions(_Checkout):
    action: Literal["read"]


class ContinueSession(_Checkout):
    action: Literal["continue"]
    tool: AIToolID
    session: SessionId


Request = Annotated[ReadSessions | ContinueSession, Field(discriminator="action")]
REQUEST: TypeAdapter[Request] = TypeAdapter(Request)
