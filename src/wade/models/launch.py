"""What the developer chose beside a launch, in the terminal or in the browser."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field

from wade.models.continuity import PullRequestKey
from wade.models.recipe import Settings
from wade.models.run import StatusAction


class LaunchChoice(Settings):
    """An absent list of moves keeps the project's automatic ones. An empty list keeps none."""

    recipe: str | None = Field(None, min_length=1)
    use_brief: bool = False
    moves: tuple[StatusAction, ...] | None = Field(None, max_length=10)
    reviewers: str = Field("", max_length=1000)  # Who to ask, in the words on screen.


class LaunchOffer(Settings):
    """The optional actions this project and recipe allow right now."""

    moves: tuple[StatusAction, ...]
    automatic: tuple[StatusAction, ...]
    warnings: tuple[str, ...]
    reviewers: str
    may_skip_plan: bool


class ExistingWork(Settings):
    """Changes made outside a WADE delivery, exactly as the developer last read them."""

    path: Path  # The server's own observation, never a path from the browser.
    pr: int | None = None
    pull: PullRequestKey | None = None
    task: str | None = None
    title: str | None = None
    seen: str = Field("", pattern=r"^([a-f0-9]{64})?$")  # Empty while it is being read.
