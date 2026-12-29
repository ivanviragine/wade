"""Public JSON fields shared by the Comitia and Magoo CLIs."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Refusal(BaseModel):
    error: str | None = None
    refusals: tuple[str, ...] = ()


class Position(BaseModel):
    participant: str
    position: str


class Disagreement(BaseModel):
    topic: str
    positions: tuple[Position, ...]

    def describe(self) -> str:
        return (
            self.topic
            + " · "
            + " / ".join(f"{p.participant} — {p.position}" for p in self.positions)
        )


class Totals(BaseModel):
    turns: int
    reported_turns: dict[str, int] = {}
    total_tokens: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None


class Measurement(BaseModel):
    amount: Decimal | None = Field(ge=0, allow_inf_nan=False)
    reported: int = Field(ge=0)
    unit: str


class Measurements(BaseModel):
    version: Literal[1]
    owner: Literal["magoo", "comitia"]
    run: int = Field(gt=0)
    revision: int = Field(ge=0)
    scope: Literal["invocation"]
    source: Literal["owner"]
    returned: int = Field(ge=0)
    uncertain: int | None = Field(ge=0)
    refused: int = Field(ge=0)
    basis: str | None
    metrics: dict[str, Measurement]

    @property
    def eligible(self) -> int | None:
        return self.returned + self.uncertain if self.uncertain is not None else None

    @model_validator(mode="after")
    def consistent(self) -> Measurements:
        cost = self.metrics.get("reported_cost_usd")
        if not cost or cost.unit != "USD":
            raise ValueError("Expected owner usage in USD")
        for metric in self.metrics.values():
            if metric.reported > self.returned or bool(metric.reported) != (
                metric.amount is not None
            ):
                raise ValueError("Inconsistent measurement coverage")
        return self


class Summary(Measurements):
    """Only a sealed owner total can supply a session price."""

    segment: Literal["review", "panel"]
    frozen: Literal[True]


class Sessions(BaseModel):
    count: int | None
    reported_cost_usd: float | None = Field(ge=0, allow_inf_nan=False)
    summary: Summary | None = Field(None, exclude_if=lambda v: v is None)

    @property
    def fully_priced(self) -> bool:
        s = self.summary
        return bool(s and s.eligible and s.metrics["reported_cost_usd"].reported == s.eligible)

    cost_reported_by: tuple[str, ...] = ()
    tokens_by_tool: dict[str, Totals]


def panel_usage(value: object, owner: str, run: int) -> Sessions | None:
    """An unavailable measurement must never veto an otherwise verified review."""
    try:
        summary = Summary.model_validate(value)
        if (
            summary.owner != owner
            or summary.run != run
            or summary.segment != ("review" if owner == "magoo" else "panel")
        ):
            return None
        return Sessions(
            count=summary.eligible,
            reported_cost_usd=summary.metrics["reported_cost_usd"].amount,
            summary=summary,
            tokens_by_tool={},
        )
    except (ValueError, OverflowError):
        return None


class Subset(BaseModel):
    returned: int = Field(strict=True, ge=0)
    uncertain: int | None = Field(strict=True, ge=0)
    reported: int = Field(strict=True, ge=0)
    amount: Decimal | None = Field(ge=0, allow_inf_nan=False)
    unit: Literal["USD"]


class Signals(BaseModel):
    """Count-only context. Extra owner text and identities are discarded."""

    version: Literal[1]
    owner: Literal["magoo", "comitia"]
    run: int = Field(strict=True, gt=0)
    revision: int = Field(strict=True, ge=0)
    new_open: int = Field(strict=True, ge=0)
    rechecked: int = Field(strict=True, ge=0)
    still_open: int = Field(strict=True, ge=0)
    resolved: int = Field(strict=True, ge=0)
    material_changed: bool | None = Field(None, strict=True)
    files: int | None = Field(None, strict=True, ge=0)
    prior_files: int | None = Field(None, strict=True, ge=0)
    decisions: int | None = Field(None, strict=True, ge=0)
    missing_turns: int | None = Field(None, strict=True, ge=0)
    disagreements: int | None = Field(None, strict=True, ge=0)
    corroborated_open: int | None = Field(None, strict=True, ge=0)
    unsuccessful: Subset
    retries: Subset


def panel_signals(value: object, sessions: Sessions | None) -> Signals | None:
    summary = sessions.summary if sessions else None
    if not summary:
        return None
    try:
        info = Signals.model_validate(value)
        if (info.owner, info.run, info.revision) != (summary.owner, summary.run, summary.revision):
            return None
        if info.resolved + info.still_open > info.rechecked:
            return None
        price = summary.metrics["reported_cost_usd"]
        for part in (info.unsuccessful, info.retries):
            if (
                part.returned > summary.returned
                or part.reported > min(price.reported, part.returned)
                or bool(part.reported) != (part.amount is not None)
                or (
                    part.amount is not None and (price.amount is None or part.amount > price.amount)
                )
            ):
                return None
        return info
    except ValueError:
        return None
