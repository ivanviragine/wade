"""What a page shows from text, Git and CI. Reading any of it changes nothing."""

from __future__ import annotations

from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import BaseModel, Field, TypeAdapter

from wade.models.activity import Alias
from wade.models.recipe import Settings
from wade.models.repo_groups import Key


class LocalReviews(Settings):
    project: Alias
    mark: str = Field(pattern=r"^[a-f0-9]{8}$")
    group: Key | None = None


class RequestedReview(LocalReviews):
    card: str
    number: int = Field(strict=True, gt=0)
    head: str = Field(min_length=1)


REVIEW = TypeAdapter(RequestedReview | LocalReviews)


class ReviewRow(BaseModel):
    store: str = Field(pattern=r"^[a-f0-9]{10}$")
    run: int = Field(gt=0)
    status: str


class ReviewHistory(BaseModel):
    runs: tuple[ReviewRow, ...]


class ReviewHint(Settings):
    message: str
    command: str = ""


class Rich(Settings):
    """One piece of formatted text. The page builds its own elements from these names only."""

    tag: Literal[
        "p",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "li",
        "blockquote",
        "pre",
        "hr",
        "table",
        "tr",
        "th",
        "td",
        "strong",
        "em",
        "s",
        "code",
        "a",
        "br",
    ]
    href: str | None = None
    start: int | None = None  # The first number of an ordered list.
    children: tuple[str | Rich, ...] = ()


class Document(Settings):
    blocks: tuple[str | Rich, ...]


class Hunk(Settings):
    old: int
    new: int
    title: str  # What Git names as its surroundings, such as a function.
    lines: tuple[str, ...]  # With Git's own first character.


class Patch(Settings):
    path: str
    was: str | None = None  # Its earlier name.
    notes: tuple[str, ...] = ()
    hunks: tuple[Hunk, ...] = ()
    cut: int = 0  # Lines that are too many to show.


class Patches(Settings):
    files: tuple[Patch, ...]
    more: int = 0


class FailedCheck(Settings):
    name: str
    result: str
    summary: str = ""
    log: str = Field("", repr=False)
    # All of it, to look for excluded files before a part goes anywhere. Never leaves this process.
    whole: str = Field("", repr=False, exclude=True)
    url: str | None = None
    on_base: bool = False  # It fails without this change as well.


class Advice(Settings):
    """An assistant's reading of the failed steps. It only counts for exactly these."""

    head: str
    seen: str  # A digest of the failed checks it read. A new attempt has others.
    number: int | None = Field(None, exclude=True)
    project: Alias | None = None
    checks: tuple[str, ...] = Field((), exclude=True)  # One digest for each of them.
    by: AIToolID
    cause: str
    instruction: str  # Empty when nothing in this change can fix it.


class FailedChecks(Settings):
    head: str
    checks: tuple[FailedCheck, ...]
    project: Alias | None = Field(None, exclude=True)
    number: int | None = Field(None, exclude=True)
    marks: dict[Alias, str] = Field(default_factory=dict, exclude=True)
    advice: Advice | None = None


class Editor(Settings):
    id: str
    name: str


class Editors(Settings):
    installed: tuple[Editor, ...]
    chosen: str | None


class ReadText(Settings):
    action: Literal["text"]
    text: str = Field(max_length=500_000)


class ReadFile(Settings):
    """One file of a delivery, or of the uncommitted changes in a checkout."""

    action: Literal["file"]
    project: Alias
    path: str = Field(min_length=1, max_length=4096)
    run: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    folder: str | None = Field(None, max_length=4096)


class ReadChecks(Settings):
    action: Literal["checks"]
    project: Alias
    number: int = Field(ge=1)
    repository: str | None = None
    mark: str | None = None
    group: Key | None = None
    registered: str | None = None


class ReadEditors(Settings):
    action: Literal["editors"]


class OpenFolder(Settings):
    action: Literal["open"]
    project: Alias
    folder: str = Field(min_length=1, max_length=4096)
    editor: str


ReadRequest = Annotated[
    ReadText | ReadFile | ReadChecks | ReadEditors | OpenFolder, Field(discriminator="action")
]
READ = TypeAdapter[ReadRequest](ReadRequest)
