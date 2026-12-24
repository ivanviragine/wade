"""Ask Frankie from the page. The server sets the scope and the developer approves each launch."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import Field, TypeAdapter

from wade.models.activity import Alias, Registration
from wade.models.frankie import FrankieChoice, FrankieSettings
from wade.models.recipe import Settings


class ReadFrankie(Settings):
    action: Literal["read"]


class ChooseFrankie(Settings):
    action: Literal["ask", "save"]
    choice: FrankieChoice
    repo: Alias | None = None
    question: str = Field("", max_length=8000)


REQUEST: TypeAdapter[ReadFrankie | ChooseFrankie] = TypeAdapter(
    Annotated[ReadFrankie | ChooseFrankie, Field(discriminator="action")]
)


class FrankiePanel(Settings):
    version: str
    settings: FrankieSettings
    repo: Alias | None  # Fixed when `wade ui --repo` shows one project.
    chat_tools: tuple[AIToolID, ...]


class FrankieOperation(Settings):
    """Personal work. Its record stays in the developer's home, outside every repository."""

    # Conversations saved before the rename stay listed until they expire.
    kind: Literal["frankie", "oracle"] = "frankie"
    root: Path
    common_dir: Path
    project: Registration | None = None  # An alias alone could name another repository later.
    choice: FrankieChoice
    question: str = ""
    save: bool = False  # Remember the assistant instead of opening it.

    @property
    def alias(self) -> str | None:
        return self.project.alias if self.project else None
