"""One planning request from the CLI or the browser, before WADE resolves it."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from wade.models.recipe import Settings
from wade.models.run import PlanInput, PlanRun


class PlanOrder(Settings):
    """What the developer asked for. A saved plan keeps its own target and recipe."""

    brief: str = ""
    issue: str | None = None
    base: str | None = None
    recipe: str | None = None
    options: tuple[str, ...] = ()
    supplied: PlanInput | None = None
    estimates: tuple[str, ...] = ()
    resume: str | None = None
    publish: bool = False
    drafts: bool = False
    limit: int | None = None  # Preapproved tasks, for an unattended run.
    inspect: bool = False  # Show the plan without continuing it.


class PlanSession(BaseModel):
    """A resolved request. `display` includes a replacement that is not saved yet."""

    model_config = ConfigDict(extra="forbid")
    plan: PlanRun
    display: PlanRun
    supplied: PlanInput | None
    resumed: bool
    publish: bool
    drafts: bool
    declined: bool = False  # The plan is ready, but its tasks were not approved.
