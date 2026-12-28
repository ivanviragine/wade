"""How one developer's pages look, and whether they may notify. Nothing here affects work."""

from __future__ import annotations

from typing import Literal

from wade.models.recipe import Settings

Theme = Literal["system", "light", "dark"]


class PageSettings(Settings):
    theme: Theme = "system"
    notify: bool = True  # When an action needs an answer or ends while nobody looks at a page.
    editor: str | None = None  # What opened a folder last.


class PageChange(Settings):
    """Only what the developer just changed. Another tab can have changed the rest."""

    theme: Theme | None = None
    notify: bool | None = None
    editor: str | None = None


class Announced(Settings):
    """What some page or notification already told the developer, oldest first."""

    keys: tuple[str, ...] = ()
