"""Page choices that outlive one `wade ui`. Each start has a new address, so browsers forget."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from wade.models.page import PageChange, PageSettings
from wade.services import personal
from wade.utils import desktop, safe_state
from wade.utils.filelock import file_lock

_FILE = "page.json"


def load() -> PageSettings:
    """A damaged file only loses these choices. It must never keep the page from opening."""
    data = safe_state.read_state_file(Path.home(), personal.PERSONAL, _FILE)
    try:
        return PageSettings.model_validate_json(data) if data else PageSettings()
    except ValidationError:
        return PageSettings()


def change(update: PageChange) -> PageSettings:
    path = Path.home() / ".wade" / Path(*personal.PERSONAL) / _FILE
    with file_lock(
        path, create_parent=False
    ):  # Another tab can change another choice at the same time.
        saved = load().model_copy(update=update.model_dump(exclude_none=True))
        if not safe_state.atomic_write_state_file(
            Path.home(), personal.PERSONAL, _FILE, saved.model_dump_json().encode()
        ):
            raise personal.PersonalError(f"Cannot save ~/.wade/personal/{_FILE}.")
    return saved


def dress(page: bytes) -> bytes:
    """The document carries these choices, so its first drawing already uses them."""
    chosen = load()
    notify = ("on" if chosen.notify else "off") if desktop.supported() else "none"
    root = f'<html lang="en" data-palette="{chosen.theme}" data-notify="{notify}">'
    return page.replace(b'<html lang="en">', root.encode(), 1)
