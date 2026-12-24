"""Personal Frankie launch choices and the compact view shared by both entry points."""

from __future__ import annotations

from datetime import date

from crossby.models.ai import AIToolID
from pydantic import field_validator

from wade.models.config import ProviderID
from wade.models.daily import Coverage
from wade.models.preferences import ToolChoices
from wade.models.recipe import Participant, Settings


class FrankieChoice(Participant):
    @field_validator("model", "effort")
    @classmethod
    def option(cls, value: str | None) -> str | None:
        if value is not None and (
            not value.isprintable()
            or not value.strip()
            or value.startswith("-")
            or len(value) > 200
        ):
            raise ValueError("Use a model ID or effort level.")
        return value


class FrankieSettings(Settings):
    default: FrankieChoice | None
    tools: dict[AIToolID, ToolChoices]


class Candidate(Settings):
    project: str
    subject: str
    reason: str
    actionable: bool
    unverified_prerequisites: bool
    provider: ProviderID | None
    task_id: str | None
    pr: int | None
    estimate_minutes: int | None
    due: date | None
    status: str | None


class Briefing(Settings):
    date: date
    candidates: tuple[Candidate, ...]
    omitted: int
    coverage: tuple[Coverage, ...]
