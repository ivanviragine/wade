"""Inputs and suggestions for a standalone comparison. None authorize delivery."""

from __future__ import annotations

from pydantic import AwareDatetime, BaseModel, Field, field_validator

from wade.models.continuity import Checkout, TaskKey
from wade.models.recipe import Participant, Settings
from wade.models.task import Complexity


class WorkDiff(Settings):
    base: str
    paths: tuple[str, ...]
    digest: str
    excerpt: str = Field(repr=False, exclude=True)
    patch: bytes = Field(b"", repr=False, exclude=True)
    partial: bool


class FollowUp(Settings):
    title: str = Field(max_length=180)
    body: str = Field(max_length=4000)
    complexity: Complexity
    evidence: str = Field(max_length=600)

    @field_validator("title", "evidence")
    @classmethod
    def _one_line(cls, value: str) -> str:
        if not value.strip() or not value.isprintable():
            raise ValueError("Expected a single line of text.")
        return value.strip()

    @field_validator("body")
    @classmethod
    def _body(cls, value: str) -> str:
        text = value.replace("\r\n", "\n").strip()
        if not text or any(not (c.isprintable() or c in "\t\n") for c in text):
            raise ValueError("Expected a task description.")
        return text


class Comparison(Settings):
    summary: str = Field(min_length=1, max_length=4000)
    follow_ups: tuple[FollowUp, ...] = Field(max_length=5)


class Suggestion(BaseModel):
    id: str
    draft: FollowUp
    until: AwareDatetime | None = None
    dismissed: bool = False
    pending: bool = False
    created: TaskKey | None = None


class ScopeCheck(BaseModel):
    checkout: Checkout
    origin: str
    task: TaskKey
    title: str
    base: str
    inputs: str
    visibility: str
    local: str
    paths: tuple[str, ...]
    partial: bool
    documents: tuple[str, ...]
    destination: str
    list_id: str | None
    reviewer: Participant | None
    summary: str | None = None
    warning: str | None = None
    follow_ups: tuple[Suggestion, ...] = ()
