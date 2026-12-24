"""Personal registration and metadata-only activity records."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from wade.models.config import Tracker

Host = Literal["claude", "codex", "cursor"]
ReportFormat = Literal["plain", "markdown", "slack", "json"]
Alias = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")]

# The host matcher and the event reader must accept the same GitHub tools.
PR_TOOL_PATTERN = (
    r"(?:mcp__.+__)?(?:github_)?((?:create|merge|update)_pull_request|"
    r"mark_pull_request_ready_for_review|convert_pull_request_to_draft)"
)


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Exclusions(_Record):
    paths: tuple[str, ...] = ()
    branches: tuple[str, ...] = ()
    tasks: tuple[str, ...] = ()
    lists: tuple[str, ...] = ()

    @field_validator("paths")
    @classmethod
    def validate_paths(cls, patterns: tuple[str, ...]) -> tuple[str, ...]:
        for pattern in patterns:
            if (
                not pattern.strip()
                or pattern.startswith(("/", "!"))
                or ".." in pattern.split("/")
                or pattern.splitlines() != [pattern]
            ):
                raise ValueError("Use relative exclusion paths without negation.")
        return patterns


class Registration(_Record):
    alias: Alias
    root: Path
    common_dir: Path
    hooks: bool = True
    chat_tasks: bool = False  # Older registrations approved activity and reads only.
    provider: Tracker | None = None
    exclude: Exclusions = Exclusions()


class HostInstall(_Record):
    host: Host
    file: Path
    command: str
    post_matcher: str | None


class PersonalSkills(_Record):
    host: Host
    directory: Path
    digests: dict[str, str] = Field(default_factory=dict)


class Registry(_Record):
    enabled: bool = True
    standup_format: ReportFormat | None = None
    projects: tuple[Registration, ...] = ()
    installed: tuple[HostInstall, ...] = ()
    skills: tuple[PersonalSkills, ...] = ()


class PersonalChange(_Record):
    before: Registry
    after: Registry
    refresh_hosts: bool
    skill_targets: tuple[PersonalSkills, ...] | None = None
    notices: tuple[str, ...] = ()


class Location(_Record):
    """Branch or detached commit as observed at the time of an event."""

    common_dir: Path
    path: Path
    branch: str | None
    head: str | None = None


class DaleOrigin(_Record):
    """Only data safe for a later offline report, never session or task credentials."""

    id: str = Field(pattern=r"^ev1_[0-9a-f]{32}$")
    kind: Literal[
        "file-edit",
        "commit",
        "test-run",
        "work-note",
        "blocker-recorded",
        "pr-opened",
        "pr-ready",
        "pr-merged",
        "review-requested",
        "review-submitted",
        "review-changes-requested",
        "review-approved",
        "ci-passed",
        "ci-failed",
    ]
    tool: Host | None = None
    source: Literal["hook", "manual", "git-reconcile", "github-reconcile", "legacy"]
    outcome: Literal["passed", "failed", "cancelled", "skipped", "unknown"] | None = None


class Evidence(_Record):
    kind: Literal["start", "edit", "pr_action", "stop", "commit", "history"]
    at: AwareDatetime
    location: Location
    source: Literal["claude", "codex", "cursor", "git", "dale"]
    dale: DaleOrigin | None = None
    paths: tuple[str, ...] = ()
    partial: bool = False
    pr: int | None = Field(None, gt=0)


class ImportReport(_Record):
    events: tuple[Evidence, ...]
    notices: tuple[str, ...] = ()
    dry_run: bool
