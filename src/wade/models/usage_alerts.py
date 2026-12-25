"""A personal warning before an AI account runs out. It never blocks or starts work."""

from __future__ import annotations

from typing import Annotated, Literal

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


REQUEST: TypeAdapter[ReadAlerts | SetAlerts | DismissAlert] = TypeAdapter(
    Annotated[ReadAlerts | SetAlerts | DismissAlert, Field(discriminator="action")]
)


class AlertSettings(Settings):
    percent: Percent | None
    desktop: bool  # Whether this computer can show a notification outside the page.
    message: str = ""
