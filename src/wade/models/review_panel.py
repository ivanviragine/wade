"""Public JSON fields shared by the Comitia and Magoo CLIs."""

from __future__ import annotations

from pydantic import BaseModel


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


class Sessions(BaseModel):
    count: int
    reported_cost_usd: float | None
    cost_reported_by: tuple[str, ...] = ()
    tokens_by_tool: dict[str, Totals]
