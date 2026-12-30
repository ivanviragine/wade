"""What an assistant suggests for open review comments. Only the developer acts on it."""

from __future__ import annotations

from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import Field, TypeAdapter, ValidationError, field_validator

from wade.models.activity import Alias
from wade.models.recipe import Settings

Verdict = Literal["fix", "push_back", "decide"]


class _Delivered(Settings):
    project: Alias
    run: str = Field(pattern=r"^[a-f0-9]{32}$")


class Suggest(_Delivered):
    action: Literal["suggest"]


class PostReply(_Delivered):
    """The exact text on screen, for one conversation as the developer read it."""

    action: Literal["reply"]
    head: str
    id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=8000)
    resolve: bool = False


Request = Annotated[Suggest | PostReply, Field(discriminator="action")]
REQUEST: TypeAdapter[Request] = TypeAdapter(Request)


class Opinion(Settings):
    """All fields are required for native structured output."""

    number: int  # Of one of the comments that WADE sent.
    verdict: Verdict
    why: str
    text: str  # A note for the writer or a reply. Empty when the developer has to decide.


class Opinions(Settings):
    comments: tuple[Opinion, ...]

    @field_validator("comments", mode="before")
    @classmethod
    def individual(cls, value: object) -> object:
        if not isinstance(value, (list, tuple)):
            return value
        entries: dict[int, Opinion | None] = {}
        for row in value:
            number = row.get("number") if isinstance(row, dict) else getattr(row, "number", None)
            if type(number) is not int:
                continue
            if number in entries:
                entries[number] = None
                continue
            try:
                entries[number] = Opinion.model_validate(row, strict=True)
            except ValidationError:
                entries[number] = None
        return tuple(item for item in entries.values() if item is not None)


class Suggestion(Settings):
    """For one conversation in the wording that was read. A new reply ends it."""

    id: str
    revision: str
    verdict: Verdict
    why: str
    text: str = ""
    by: AIToolID | None = None  # None where WADE kept the comment here and says why.
