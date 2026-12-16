"""Review evidence for one GitHub PR. Requests alone never constitute a review."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field

from wade.models.recipe import Settings
from wade.models.run import Pull, ReviewRequest

BOT_LOGINS = {"codex": "chatgpt-codex-connector", "coderabbit": "coderabbitai", "bugbot": "cursor"}
TRIGGERS = {"codex": "@codex review", "coderabbit": "@coderabbitai review", "bugbot": "bugbot run"}


class ReviewSignal(Settings):
    name: str
    bot: bool
    head: str
    result: Literal[
        "approved", "changes requested", "commented", "dismissed", "running", "failed", "clean"
    ]
    at: AwareDatetime


class PullHealth(Settings):
    pr: Pull = Field(exclude=True)
    repository_id: str
    author: str | None = None
    base_head: str
    mergeable: str
    merge_state: str
    method: Literal["MERGE", "SQUASH", "REBASE"] | None
    checks: str | None
    decision: str | None
    unresolved: int
    truncated: bool
    reviews: tuple[ReviewSignal, ...]
    requested: tuple[str, ...]
    triggered: tuple[str, ...]


class ReviewStatus(Settings):
    url: str
    base: str
    head: str
    state: str
    checks: str | None
    decision: str | None
    open_threads: int
    rounds: int
    limit: int
    required: bool
    reviews: tuple[ReviewSignal, ...]
    requested: tuple[str, ...]
    triggered: tuple[str, ...]
    missing: tuple[str, ...]
    actions: tuple[ReviewRequest, ...] = ()
    magoo_available: bool = False
    local_blockers: int = 0
    notes: tuple[str, ...] = ()


class MergePreview(Settings):
    review: ReviewStatus
    base_head: str
    method: str | None
    blockers: tuple[str, ...]
    task: str
    reference: str
    checkout: str
    merged: str | None = None
