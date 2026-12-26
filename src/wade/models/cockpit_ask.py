"""Ask WADE from the page. The server sets the scope and the developer approves each launch."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import Field, TypeAdapter

from wade.models.activity import Alias, Registration
from wade.models.ask import AskChoice, AskSettings
from wade.models.recipe import Settings
from wade.models.repo_groups import Scope


class ReadAsk(Settings):
    action: Literal["read"]


class AskRequest(Settings):
    action: Literal["ask", "save"]
    choice: AskChoice
    repo: Alias | None = None
    question: str = Field("", max_length=8000)


REQUEST: TypeAdapter[ReadAsk | AskRequest] = TypeAdapter(
    Annotated[ReadAsk | AskRequest, Field(discriminator="action")]
)


class AskPanel(Settings):
    version: str
    settings: AskSettings
    repo: Alias | None  # Fixed when `wade ui --repo` shows one project.
    chat_tools: tuple[AIToolID, ...]


class AskOperation(Settings):
    """Personal work. Its record stays in the developer's home, outside every repository."""

    # Conversations saved before the rename stay listed until they expire.
    kind: Literal["ask", "oracle"] = "ask"
    root: Path
    common_dir: Path
    project: Registration | None = None  # An alias alone could name another repository later.
    choice: AskChoice
    question: str = ""
    save: bool = False  # Remember the assistant instead of opening it.

    @property
    def alias(self) -> str | None:
        return self.project.alias if self.project else None

    @property
    def scope(self) -> Scope | None:
        return Scope(repo=self.project.alias) if self.project else None
