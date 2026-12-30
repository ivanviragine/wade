"""Ask WADE from the page. The server sets the scope and the developer approves each launch."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import Field, TypeAdapter

from wade.models.activity import Alias, Registration
from wade.models.ask import AskChoice, AskSettings
from wade.models.recipe import Settings
from wade.models.repo_groups import Key, Scope


class ReadAsk(Settings):
    action: Literal["read"]


class AskRequest(Settings):
    action: Literal["ask", "save", "context"]
    choice: AskChoice
    repo: Alias | None = None
    mark: str | None = None  # Which repository that name stood for on the page.
    group: Key | None = None
    question: str = ""
    checkout: Path | None = None
    context: dict[str, str] | None = None


class PageContext(Settings):
    pointers: dict[str, str]


class Navigate(Settings):
    action: Literal["page"]
    job: str = Field(pattern=r"^[a-f0-9]{32}$")
    context: dict[str, str]


REQUEST: TypeAdapter[ReadAsk | AskRequest | Navigate] = TypeAdapter(
    Annotated[ReadAsk | AskRequest | Navigate, Field(discriminator="action")]
)


class AskPanel(Settings):
    version: str
    settings: AskSettings
    repo: Alias | None  # Fixed when `wade ui --repo` shows one project.
    chat_tools: tuple[AIToolID, ...]


class AskedProject(Settings):
    """A named group of repositories, with the ones it had when the developer asked."""

    key: Key
    name: str
    folders: tuple[Path, ...]


class AskOperation(Settings):
    """Personal work. Its record stays in the developer's home, outside every repository."""

    # Conversations saved before the rename stay listed until they expire.
    kind: Literal["ask", "oracle"] = "ask"
    root: Path
    common_dir: Path
    project: Registration | None = None  # An alias alone could name another repository later.
    repository: str | None = None  # Preserve the fixed page's marked project reference.
    group: AskedProject | None = None
    registered: str | None = None  # The whole registry shown for an unrestricted question.
    choice: AskChoice
    question: str = ""
    checkout: Path | None = None
    context: dict[str, str] | None = None
    save: bool = False  # Remember the assistant instead of opening it.

    @property
    def about(self) -> str | None:
        return self.project.alias if self.project else self.group.name if self.group else None

    @property
    def scope(self) -> Scope | None:
        if self.group:
            return Scope(project=self.group.key)
        return Scope(repo=self.repository or self.project.alias) if self.project else None

    @property
    def reads(self) -> frozenset[Path]:
        """Empty when it reads every repository."""
        return frozenset(
            (self.project.common_dir,) if self.project else self.group.folders if self.group else ()
        )
