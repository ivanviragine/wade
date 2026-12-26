"""When someone last looked at a page, and which tips they do not want to see again."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from wade.models.brief import Visit, Visits
from wade.services import personal
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_FILE = "visits.json"
_KEPT = 200
_AWAY = timedelta(minutes=30)  # Shorter breaks need no summary.
_STEP = timedelta(minutes=1)  # A page reports every few seconds. Write less often.


def _load() -> Visits:
    """A damaged file only loses these times. It must never keep the page from opening."""
    data = safe_state.read_state_file(Path.home(), personal.PERSONAL, _FILE)
    try:
        return Visits.model_validate_json(data) if data else Visits()
    except ValidationError:
        return Visits()


def _save(change: Callable[[Visits], Visits]) -> None:
    path = Path.home() / ".wade" / Path(*personal.PERSONAL) / _FILE
    with file_lock(path):  # Another `wade ui` can report at the same time.
        safe_state.atomic_write_state_file(
            Path.home(), personal.PERSONAL, _FILE, change(_load()).model_dump_json().encode()
        )


def dismissed() -> frozenset[str]:
    return frozenset(_load().dismissed)


def dismiss(key: str) -> None:
    _save(lambda v: v.model_copy(update={"dismissed": (*v.dismissed, key)[-_KEPT:]}))


def _seen(visit: Visit | None, now: datetime) -> Visit:
    if not visit:
        return Visit(looked=now)
    if now - visit.looked >= _AWAY:
        return Visit(looked=now, left=visit.looked, back=now)
    return visit.model_copy(update={"looked": now})


class Log:
    """The visits to one page, for one repository or for all of them.

    Each scope counts on its own. A look at one repository says nothing about the others.
    """

    def __init__(self, repo: str | None) -> None:
        self._page = repo or ""
        self._saved: datetime | None = None

    def _set(self, change: Callable[[Visit | None], Visit]) -> None:
        def update(visits: Visits) -> Visits:
            pages = {**visits.pages, self._page: change(visits.pages.get(self._page))}
            return visits.model_copy(update={"pages": pages})

        _save(update)

    def look(self, now: datetime) -> None:
        """Someone has the page in front of them."""
        if self._saved and timedelta() <= now - self._saved < _STEP:
            return
        self._saved = now

        # The page learns about its running actions from the same request. That must go on.
        with suppress(OSError):
            self._set(lambda visit: _seen(visit, now))

    def absence(self, now: datetime) -> Visit | None:
        """The first reading can come before the page reports that someone is back."""
        visit = _seen(_load().pages.get(self._page), now)
        return visit if visit.left and visit.back else None

    def read(self, now: datetime, left: datetime, project: str | None) -> None:
        def acknowledge(visit: Visit | None) -> Visit:
            current = _seen(visit, now)
            if current.left != left:  # Another tab may have returned from a later break.
                return current
            if project is None:
                return Visit(looked=now)
            if project in current.read_projects:
                return current
            return current.model_copy(update={"read_projects": (*current.read_projects, project)})

        self._set(acknowledge)
