"""Ask Oracle from the page. The server sets the scope and the developer approves each launch."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import Field, TypeAdapter

from wade.models.activity import Alias, Registration
from wade.models.oracle import OracleChoice, OracleSettings
from wade.models.recipe import Settings


class ReadOracle(Settings):
    action: Literal["read"]


class ChooseOracle(Settings):
    action: Literal["ask", "save"]
    choice: OracleChoice
    repo: Alias | None = None
    question: str = Field("", max_length=8000)


REQUEST: TypeAdapter[ReadOracle | ChooseOracle] = TypeAdapter(
    Annotated[ReadOracle | ChooseOracle, Field(discriminator="action")]
)


class OraclePanel(Settings):
    version: str
    settings: OracleSettings
    repo: Alias | None  # Fixed when `wade ui --repo` shows one project.
    chat_tools: tuple[AIToolID, ...]


class OracleOperation(Settings):
    """Personal work. Its record stays in the developer's home, outside every repository."""

    kind: Literal["oracle"] = "oracle"
    root: Path
    common_dir: Path
    project: Registration | None = None  # An alias alone could name another repository later.
    choice: OracleChoice
    question: str = ""
    save: bool = False  # Remember the assistant instead of opening it.

    @property
    def alias(self) -> str | None:
        return self.project.alias if self.project else None
