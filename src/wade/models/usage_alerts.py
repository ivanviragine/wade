"""A personal warning before an AI account runs out. It never blocks or starts work."""

from __future__ import annotations

from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import AwareDatetime, Field, TypeAdapter

from wade.models.recipe import Settings

Percent = Annotated[int, Field(ge=1, le=100)]
Key = Annotated[str, Field(pattern=r"^[a-f0-9]{16}$")]


class Told(Settings):
    """One warning per limit until it resets."""

    until: AwareDatetime
    at: AwareDatetime | None = None  # Tells this warning from the next one about the same limit.
    dismissed: bool = False


class AlertRecord(Settings):
    percent: Percent | None = None  # None turns warnings off.
    told: dict[str, Told] = Field(default_factory=dict)


class UsageAlert(Settings):
    """Display text only. The key is a digest, never a provider's account or pool ID."""

    key: Key
    at: AwareDatetime | None
    tool: str
    title: str
    body: str


class ReadAlerts(Settings):
    action: Literal["read"]


class SetAlerts(Settings):
    action: Literal["set"]
    percent: Percent | None


class DismissAlert(Settings):
    action: Literal["dismiss"]
    key: Key


class ReadRoom(Settings):
    """Asked once for the tools of one launch, before it starts."""

    action: Literal["room"]
    tools: tuple[AIToolID, ...] = Field(min_length=1, max_length=12)


Request = Annotated[ReadAlerts | SetAlerts | DismissAlert | ReadRoom, Field(discriminator="action")]
REQUEST: TypeAdapter[Request] = TypeAdapter(Request)


class Tight(Settings):
    """A tool that could run out during the work it is about to get."""

    tool: AIToolID
    used: int  # Percent of its fullest limit.
    title: str
    body: str


class Room(Settings):
    """Without a chosen level WADE reads no account, so `tight` then says nothing."""

    percent: Percent | None
    tight: tuple[Tight, ...] = ()


class AlertSettings(Settings):
    percent: Percent | None
    desktop: bool  # Whether this computer can show a notification outside the page.
    message: str = ""
