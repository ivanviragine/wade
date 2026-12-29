"""Public measurements from Magoo. These cannot supply an approval or a panel price."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from wade.models.review_panel import Measurement, Measurements, Signals

Count = Annotated[int, Field(strict=True, ge=0)]
Phase = Literal[
    "baseline", "reviewer", "quick_challenge", "challenger", "synthesizer", "final-challenge"
]
Status = Literal["open", "resolved", "dismissed", "refuted", "unconfirmed"]


class Segment(Measurements):
    model_config = ConfigDict(strict=True)

    segment: Phase | Literal["follow_up"]
    frozen: bool
    outcomes: dict[str, Count]


class Activity(BaseModel):
    revision: Count
    returned: Count
    uncertain: Count | None
    refused: Count
    unsuccessful: Count
    metrics: dict[str, Measurement]

    @property
    def calls(self) -> int | None:
        return self.returned + self.uncertain if self.uncertain is not None else None


class Estimate(BaseModel):
    usd: Decimal | None = Field(ge=0, allow_inf_nan=False)
    cost_samples: Count
    seconds: Decimal | None = Field(ge=0, allow_inf_nan=False)
    samples: Count

    @model_validator(mode="after")
    def consistent(self) -> Estimate:
        if (
            self.cost_samples > self.samples
            or bool(self.samples) != (self.seconds is not None)
            or bool(self.cost_samples) != (self.usd is not None)
        ):
            raise ValueError("Missing historical sample or median")
        return self


class Impact(BaseModel):
    claims: Count
    confirmed_claims: Count
    dropped_claims: Count
    findings: dict[Status, Count]
    withheld: Count
    prior: int | None = Field(strict=True, gt=0)
    rechecked: dict[Status, Count]

    @classmethod
    def from_report(cls, data: object) -> Impact:
        if not isinstance(data, dict) or not isinstance(data.get("rechecked"), dict):
            raise ValueError("Expected review impact")
        # Magoo maps finding IDs to statuses. Keep only counts, never those IDs.
        return cls.model_validate({**data, "rechecked": Counter(data["rechecked"].values())})


class ReviewDetails(BaseModel):
    run: int = Field(gt=0)
    revision: Count
    phases: dict[Phase, Activity] = {}
    preview: Estimate | None = None
    impact: Impact | None = None
    signals: Signals | None = Field(None, exclude_if=lambda v: v is None)
    follow_up: Activity | None = None
