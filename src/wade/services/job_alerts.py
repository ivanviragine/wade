"""Tell a developer who is elsewhere that an action needs them. It never answers or stops one."""

from __future__ import annotations

import threading
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from wade.models.cockpit import JobView
from wade.models.page import Announced
from wade.services import job_views, page_settings, personal
from wade.utils import desktop, safe_state
from wade.utils.filelock import file_lock

_FILE = "announced-actions.json"
_KEPT = 200
EVERY = 2.0  # Seconds between looks at the actions while `wade ui` runs.
_LOOKING = 12.0  # A page asks at least every 8 seconds, and at once when someone leaves it.
_SETTLE = 4.0  # Longer than one look, so a page in another `wade ui` can say it showed this.
_RECENT = timedelta(minutes=2)
_ENDS = {"done": "finished", "failed": "failed", "interrupted": "stopped unexpectedly"}


def _events(view: JobView) -> dict[str, tuple[str, str]]:
    """What is worth leaving other work for. Whoever pressed Stop already knows."""
    where = f"{view.subject} · {view.project}"
    if view.question:
        return {f"{view.id} {view.question.id}": ("WADE needs your answer", where)}
    if view.sign_in:
        return {f"{view.id} sign-in": ("WADE needs your approval", where)}
    if view.live:
        if not view.ready:
            return {}
        title = f"WADE · {view.label} is ready for you to finish"
        return {f"{view.id} ready {view.terminal}": (title, where)}
    how = _ENDS.get(view.state)
    if not how or datetime.now(UTC) - view.updated > _RECENT:
        return {}  # An old result can join the list again when an exclusion changes.
    title = f"WADE · {view.label} {'paused' if view.unfinished else how}"
    told = f"{where}\n{view.message}" if view.message else where
    return {f"{view.id} ended": (title, told[:240])}


def _claim(keys: list[str]) -> set[str]:
    """Two servers can watch the same action. Return what neither has announced yet."""
    path = Path.home() / ".wade" / Path(*personal.PERSONAL) / _FILE
    with file_lock(path):
        data = safe_state.read_state_file(Path.home(), personal.PERSONAL, _FILE)
        try:
            earlier = Announced.model_validate_json(data).keys if data else ()
        except ValidationError:
            earlier = ()
        fresh = [key for key in keys if key not in earlier]
        if not fresh:
            return set()
        record = Announced(keys=(*earlier, *fresh)[-_KEPT:])
        saved = safe_state.atomic_write_state_file(
            Path.home(), personal.PERSONAL, _FILE, record.model_dump_json().encode()
        )
    # Without a record, the next look would announce it again and again.
    return set(fresh) if saved else set()


class Watch:
    """Runs inside `wade ui`. The page says when someone is looking at it."""

    def __init__(self, repo: str | None) -> None:
        self._repo = repo
        self._viewers: dict[str, float] = {}
        self._lock = threading.Lock()
        self._running = threading.Lock()
        self._next = 0.0
        self._known: set[str] | None = None
        self._due: dict[str, float] = {}
        self._seen = time.monotonic()  # Someone just opened it.

    def look(self, viewer: str | None, watching: bool) -> None:
        if not viewer:
            return
        now = time.monotonic()
        with self._lock:
            self._viewers = {k: at for k, at in self._viewers.items() if now - at < _LOOKING}
            self._viewers.pop(viewer, None)
            if watching:
                self._viewers[viewer] = self._seen = now

    def unseen(self, now: float) -> float:
        """Seconds since someone last had a page in front of them."""
        return now - self._seen

    def watched(self, now: float) -> bool:
        with self._lock:
            return any(now - at < _LOOKING for at in self._viewers.values())

    def tick(self) -> None:
        """The server calls this about twice a second. It must return at once."""
        if time.monotonic() >= self._next:
            self._next = time.monotonic() + EVERY
            threading.Thread(target=self._quietly, daemon=True).start()

    def _quietly(self) -> None:
        if not self._running.acquire(blocking=False):
            return
        try:
            # An unreadable repository already shows on the page.
            with suppress(Exception):
                self.check(time.monotonic())
        finally:
            self._running.release()

    def check(self, now: float) -> None:
        events: dict[str, tuple[str, str]] = {}
        for view in job_views.recent(self._repo).jobs:
            events.update(_events(view))
        if self._known is None:
            # Whatever waited before this page opened is already at its top.
            self._known = set(events)
            return
        # An answer or a new question makes the earlier one worthless.
        self._due = {key: at for key, at in self._due.items() if key in events}
        for key in events.keys() - self._known:
            self._due.setdefault(key, now)
        self._known &= events.keys()
        watched = self.watched(now)
        ripe = [key for key, at in self._due.items() if watched or now - at >= _SETTLE]
        if not ripe:
            return
        for key in ripe:
            del self._due[key]
        self._known.update(ripe)
        mine = _claim(ripe)
        if watched or not page_settings.load().notify:
            return
        told = [events[key] for key in ripe if key in mine]
        if len(told) == 1:
            desktop.notify(*told[0])
        elif told:
            desktop.notify(
                f"{len(told)} WADE actions need a look", "\n".join(title for title, _ in told)[:240]
            )
