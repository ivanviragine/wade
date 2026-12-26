"""Tracker and knowledge settings used by both personal and managed work."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, field_validator, model_validator

from wade.models.project import StatusBoard


class ProviderID(StrEnum):
    """Canonical identifiers for task providers."""

    GITHUB = "github"
    CLICKUP = "clickup"
    MARKDOWN = "markdown"


class ProviderConfig(BaseModel):
    """Provider-specific configuration."""

    name: ProviderID = ProviderID.GITHUB
    project: str | None = None
    api_token_env: str | None = None
    settings: dict[str, str] = {}


StatusEvent = Literal["started", "ready", "draft", "merged"]
StatusMode = Literal["suggest", "automatic", "off"]


class StatusRule(BaseModel, frozen=True, extra="forbid"):
    """An event can have its own destination without changing the meaning of completion."""

    mode: StatusMode = "suggest"
    status: str | None = None

    @field_validator("mode", mode="before")
    @classmethod
    def yaml_off(cls, value: object) -> object:
        # PyYAML reads an unquoted off as false.
        return "off" if value is False else value

    @field_validator("status")
    @classmethod
    def native_name(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or value.strip() != value or "\n" in value):
            raise ValueError("Use a status name without blank lines or surrounding spaces.")
        return value


class Tracker(ProviderConfig, frozen=True, extra="forbid"):
    """Keep credentials out of the project file. Only store their environment name."""

    status_aliases: dict[
        Literal["todo", "in_progress", "in_review", "blocked", "done"], tuple[str, ...]
    ] = {}
    status_rules: dict[StatusEvent, StatusRule] = {}
    status_board: StatusBoard | None = None

    def rule(self, event: StatusEvent) -> StatusRule:
        return self.status_rules.get(event, StatusRule())

    @model_validator(mode="after")
    def validate_scope(self) -> Tracker:
        if self.api_token_env is not None and (
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.api_token_env)
            or self.api_token_env.startswith("pk_")
        ):
            raise ValueError("Give an environment variable name, never a token.")
        if any(
            not names or any(not s.strip() for s in names) for names in self.status_aliases.values()
        ):
            raise ValueError("Each status needs at least one nonblank name.")
        allowed = {
            ProviderID.CLICKUP: {"team_id", "list_id", "space_id"},
            ProviderID.MARKDOWN: {"path"},
            ProviderID.GITHUB: set(),
        }
        if self.settings.keys() - allowed[self.name]:
            raise ValueError("Unsupported provider setting. Keep tokens in the environment.")
        if self.status_board and self.name != ProviderID.GITHUB:
            raise ValueError("A status board requires GitHub Issues.")
        if self.status_board and self.rule("merged").status:
            raise ValueError("GitHub merge rules control issue closure. Omit the status name.")
        if (
            self.name != ProviderID.CLICKUP
            and not self.status_board
            and any(event != "merged" or rule.status for event, rule in self.status_rules.items())
        ):
            raise ValueError("This tracker supports only a merged rule with no status override.")
        if self.name == ProviderID.CLICKUP and not all(
            self.settings.get(key, "").strip() for key in ("team_id", "list_id")
        ):
            raise ValueError("ClickUp requires team_id and list_id in provider.settings")
        return self


class KnowledgeConfig(BaseModel):
    """Project knowledge file configuration."""

    enabled: bool = False
    path: str = "KNOWLEDGE.md"
