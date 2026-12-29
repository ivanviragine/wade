"""Personal preferences never carry tracker, credential, command or approval fields."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import Field, StrictInt, model_validator

from wade.models.ask import AskChoice
from wade.models.recipe import GitHubReviewer, Settings
from wade.models.task import Complexity

CREDENTIAL = re.compile(
    r"\b(?:pk_|gh[pousr]_|github_pat_|sk-)[a-z0-9_-]{5,}|(?:token|api_key)\s*=\s*\S+", re.I
)
Seconds = Annotated[StrictInt, Field(ge=1, le=120)]
Scope = Literal["global", "local"]
Starter = Literal["quick-fix", "feature", "rigorous"]


class Timeouts(Settings):
    github: Seconds | None = None
    clickup: Seconds | None = None


class Defaults(Settings):
    assistant: AskChoice | None = None
    timeouts: Timeouts = Timeouts()
    # Suggestions for new shared files only.
    recipes: dict[Complexity, Starter] = Field(default_factory=dict)
    reviewers: tuple[GitHubReviewer, ...] = ()

    @model_validator(mode="after")
    def no_credentials(self) -> Defaults:
        fields = [*self.reviewers]
        if self.assistant:
            fields += [self.assistant.model or "", self.assistant.effort or ""]
        if any(CREDENTIAL.search(field) for field in fields):
            raise ValueError("Keep credentials out of personal defaults.")
        return self


class Layers(Settings):
    everywhere: Defaults
    checkout: Defaults
    revision: str
    effective: AskChoice | None = None
    source: Literal["global", "local", "repository", "detected"] = "detected"
