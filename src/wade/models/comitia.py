"""The part of Comitia's public check, runs and report JSON used by WADE."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from wade.models.review_panel import Disagreement, Sessions, Signals


class RecipeInfo(BaseModel):
    name: str
    source: str
    primary_type: str
    tools: tuple[str, ...]
    missing: tuple[str, ...]
    human: bool
    mcp: bool
    flexible: bool
    format: str = ""

    @property
    def compatible(self) -> bool:
        return (
            self.primary_type == "findings"
            and self.format != "delphi"
            and not self.human
            and not self.mcp
        )


class Recipes(BaseModel):
    recipes: list[str]
    builtins: list[str]
    details: tuple[RecipeInfo, ...] | None = None


class Person(BaseModel):
    tool: str
    model: str | None
    effort: str | None


class Seat(Person):
    id: str
    role: Literal["participant", "report writer", "synthesizer"]
    commands: bool
    mcp: tuple[object, ...] = ()


class Material(BaseModel):
    path: str
    sha256: str


class Preview(BaseModel):
    version: int = 1
    integration_version: int | None = None
    origin: str | None = None
    launch_key: str | None = None
    recipe_sha: str | None = None
    primary: str | None = None
    declared: dict[str, str] = {}
    require_blocked: tuple[str, ...] = ()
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


class NamedOutput(BaseModel):
    type: str
    status: str
    value: object = None


class LinkedReport(BaseModel):
    integration_version: Literal[1]
    origin: str
    launch_key: str
    plan_id: str
    root: str
    recipe_sha: str
    declared: dict[str, str]
    primary: str
    material: tuple[Material, ...]
    run: int = Field(gt=0)
    approval: str
    approved_via: str
    recipe: str
    format: str
    goal: str
    prior: int | None
    status: str
    completed: tuple[str, ...]
    outputs: dict[str, NamedOutput]
    failures: tuple[object, ...]
    disagreements: tuple[Disagreement, ...]
    usage_summary_v1: object = None
    insights_v1: object = None


class ComitiaReview(Preview):
    """A local reference to one concrete method. Comitia keeps its own transcripts."""

    advice: str | None = None
    run_id: int | None = None
    approved_via: str | None = None
    status: str | None = None
    disagreements: tuple[Disagreement, ...] = ()
    findings: tuple[Finding, ...] = ()
    signals: Signals | None = Field(None, exclude_if=lambda v: v is None)
    sessions: Sessions | None = None
