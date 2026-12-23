"""Stable project, path and built-in references for recipe methods."""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Any

from pydantic import BaseModel, field_validator, model_validator

_NAMED_SKILL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

BUILTIN_METHODOLOGY_SKILLS: tuple[str, ...] = (
    "planning",
    "plan-cleanup",
    "implementation",
    "code-cleanup",
    "plan-review",
    "code-review",
)


class SkillSource(StrEnum):
    """Namespace used to resolve a skill reference."""

    BUILTIN = "builtin"
    PROJECT = "project"
    PATH = "path"


class SkillRef(BaseModel, frozen=True):
    """A validated ``builtin:``, ``project:``, or repository-relative ``path:`` ref."""

    source: SkillSource
    value: str

    @model_validator(mode="before")
    @classmethod
    def _parse_string(cls, raw: Any) -> Any:
        if not isinstance(raw, str):
            return raw
        prefix, separator, value = raw.partition(":")
        if not separator:
            raise ValueError(
                "Skill references require an explicit builtin:, project:, or path: prefix"
            )
        return {"source": prefix, "value": value}

    @field_validator("value")
    @classmethod
    def _valid_value(cls, value: str, info: Any) -> str:
        if not value or value != value.strip():
            raise ValueError("Skill reference value must be non-empty and have no edge whitespace")
        source = info.data.get("source")
        if source in (SkillSource.BUILTIN, SkillSource.PROJECT):
            if not _NAMED_SKILL_RE.fullmatch(value):
                raise ValueError(
                    "Named skill references may contain only letters, digits, '.', '_', and '-'"
                )
            return value

        path = PurePosixPath(value)
        if (
            path.is_absolute()
            or "\\" in value
            or path.as_posix() != value
            or any(part in ("", ".", "..") for part in path.parts)
        ):
            raise ValueError("path: skill references must be normalized repository-relative paths")
        return path.as_posix()

    @property
    def canonical(self) -> str:
        """Return the stable serialized reference."""

        return f"{self.source.value}:{self.value}"

    def __str__(self) -> str:
        return self.canonical
