"""The part of Comitia's public check, runs and report JSON used by WADE."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Refusal(BaseModel):
    error: str | None = None
    refusals: tuple[str, ...] = ()


class Person(BaseModel):
    tool: str
    model: str | None
    effort: str | None


class Seat(Person):
    id: str
    role: Literal["participant", "report writer"]
    commands: bool


class Material(BaseModel):
    path: str
    sha256: str


class Preview(BaseModel):
    plan_id: str = Field(pattern=r"^[a-f0-9]+$")
    root: str
    recipe: str
    format: str
    approval: Literal["host", "strict", "none"]
    prior: int | None
    goal: str
    seats: tuple[Seat, ...]
    material: tuple[Material, ...]
    refusals: tuple[str, ...]


class Entry(BaseModel):
    run: int = Field(gt=0)
    recipe: str
    goal: str | None
    prior: int | None
    material: tuple[str, ...]
    status: str


class History(BaseModel):
    runs: tuple[Entry, ...]


class Answer(Person):
    id: str
    stated: int | None = Field(ge=0)


class Finding(BaseModel):
    id: str
    title: str
    detail: str
    severity: Literal["blocker", "advice"]
    status: Literal["open", "resolved", "dismissed"]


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
    tokens_by_tool: dict[str, Totals]


class Report(Entry):
    format: str
    approval: str
    approved_via: str
    participants: tuple[Answer, ...]
    written_by: Person
    sessions: Sessions | None = None
    failures: tuple[object, ...]
    findings: tuple[Finding, ...]
    disagreements: tuple[Disagreement, ...]


class ComitiaReview(Preview):
    """A local reference to one concrete method. Comitia keeps its own transcripts."""

    run_id: int | None = None
    approved_via: str | None = None
    status: str | None = None
    disagreements: tuple[Disagreement, ...] = ()
    findings: tuple[Finding, ...] = ()
    sessions: Sessions | None = None
