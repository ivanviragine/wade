"""Connect a calendar from the page. The client file stays out of the action's record."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from wade.models.recipe import Settings


class ReadCalendar(Settings):
    action: Literal["read"]


class ConnectCalendar(Settings):
    action: Literal["connect"]
    file: str = Field(min_length=1, max_length=20_000, repr=False)  # What the developer chose.


class ChangeCalendar(Settings):
    """Work with the connection saved on this computer."""

    action: Literal["reconnect", "disconnect"]


REQUEST: TypeAdapter[ReadCalendar | ConnectCalendar | ChangeCalendar] = TypeAdapter(
    Annotated[ReadCalendar | ConnectCalendar | ChangeCalendar, Field(discriminator="action")]
)


class CalendarPanel(Settings):
    saved: bool
    problem: str = ""


class CalendarOperation(Settings):
    """Personal work. Its record stays in the developer's home, outside every repository."""

    kind: Literal["calendar"] = "calendar"
    root: Path
    common_dir: Path
    action: Literal["connect", "reconnect", "disconnect"]
    order: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")  # The digest of the client file.
    alias: None = None
