"""Personal Oracle launch choices and the compact view shared by both entry points."""

from __future__ import annotations

from datetime import date

from crossby.models.ai import AIToolID, EffortLevel
from pydantic import field_validator

from wade.models.config import ProviderID
from wade.models.daily import Coverage
from wade.models.recipe import Participant, Settings


class OracleChoice(Participant):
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


class OracleTool(Settings):
    supports_model: bool
    efforts: tuple[EffortLevel, ...]


class OracleSettings(Settings):
    default: OracleChoice | None
    tools: dict[AIToolID, OracleTool]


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
