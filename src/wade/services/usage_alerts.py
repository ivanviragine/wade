"""Tell the developer once when an AI account nears its limit. Nothing here stops or moves work."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from datetime import time as clock
from pathlib import Path

from crossby.ai_tools import account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, QuotaWindow, UsageStatus
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.models.usage_alerts import (
    REQUEST,
    AlertRecord,
    AlertSettings,
    ReadAlerts,
    ReadRoom,
    Room,
    SetAlerts,
    Tight,
    Told,
    UsageAlert,
)
from wade.services import account_limits, personal
from wade.services.account_limits import Limits, Readings
from wade.utils import desktop, safe_state
from wade.utils.filelock import file_lock

_FILE = "usage-alerts.json"
_SHOWN = f"~/.wade/personal/{_FILE}"
EVERY = 300.0  # Seconds between checks while `wade ui` runs.
_RECENT = 60.0
_UNKNOWN_RESET = timedelta(days=1)
_DIP = 5  # A rolling limit can hover around the chosen level. Warn again only after a real drop.
_ROOM = 10  # Suggest a tool only when it is clearly further from its own limits.


def _load() -> AlertRecord:
    try:
        data = safe_state.read_state_file_strict(Path.home(), personal.PERSONAL, _FILE)
        return AlertRecord.model_validate_json(data)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return AlertRecord()
        raise personal.PersonalError(f"Cannot read {_SHOWN}.") from exc
    except ValidationError:
        raise personal.PersonalError(f"Invalid usage alerts. Check {_SHOWN}.") from None


@contextmanager
def _locked() -> Iterator[AlertRecord]:
    """Two pages can be open. Only one of them may claim a new warning."""
    path = Path.home() / ".wade" / Path(*personal.PERSONAL) / _FILE
    with file_lock(path, create_parent=False):
        yield _load()


def _save(record: AlertRecord) -> None:
    if not safe_state.atomic_write_state_file(
        Path.home(), personal.PERSONAL, _FILE, record.model_dump_json().encode()
    ):
        raise personal.PersonalError(f"Cannot save {_SHOWN}.")


def level() -> int | None:
    return _load().percent


def choose(percent: int | None) -> None:
    with _locked() as record:
        _save(record.model_copy(update={"percent": percent}))


def dismiss(key: str) -> None:
    with _locked() as record:
        if told := record.told.get(key):
            seen = told.model_copy(update={"dismissed": True})
            _save(record.model_copy(update={"told": {**record.told, key: seen}}))


def _key(tool: AIToolID, window: QuotaWindow) -> str:
    parts = (tool, window.pool_id, window.window_id, window.name, window.period)
    return hashlib.sha256("\0".join(str(part) for part in parts).encode()).hexdigest()[:16]


def _when(moment: datetime, now: datetime) -> str:
    local = moment.astimezone()
    if local.date() == now.astimezone().date():
        return f"today at {local:%H:%M}"
    return f"{local:%a} {local.day} {local:%b} at {local:%H:%M}"


def _until(window: QuotaWindow, now: datetime) -> datetime:
    """When this warning is over. A day without a time ends after that whole day."""
    if window.resets_at:
        return window.resets_at
    if day := account_limits.reset_day(window):
        after = datetime.combine(day + timedelta(days=1), clock(), UTC)
        if after > now:
            return after
    return now + _UNKNOWN_RESET


def _roomier(readings: Readings, tool: AIToolID, percent: int, now: datetime) -> str:
    """Name up to three other tools whose every known limit is well below the chosen level."""
    found = []
    for other, usage in readings:
        levels = [used for _, used in account_limits.windows(usage, now)]
        whole = usage.status == UsageStatus.AVAILABLE  # A partial reading can miss a full limit.
        if other != tool and whole and levels and max(levels) <= percent - _ROOM:
            found.append((max(levels), account_usage.usage_tool_name(other)))
    names = [name for _, name in sorted(found)[:3]]
    if not names:
        return ""
    listed = " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))
    return f" {listed} {'has' if len(names) == 1 else 'have'} more room."


def _describe(
    readings: Readings,
    tool: AIToolID,
    usage: AccountUsage,
    window: QuotaWindow,
    used: float,
    percent: int,
    now: datetime,
) -> tuple[str, str]:
    name = account_usage.usage_tool_name(tool)
    limit = account_limits.label(usage, window)
    part = account_limits.only_for(usage, window)
    reset = ""
    if window.resets_at:
        reset = f" resets {_when(window.resets_at, now)}"
    elif day := account_limits.reset_day(window):
        reset = f" resets on {day.day} {day:%b}"
    title = f"{name} is at {int(used)}%"
    if used >= 100:
        title = f"{name} has no quota left" + (f" for {part}" if part else "")
    body = f"Its {limit}{reset}." if reset else f"This is its {limit}."
    return title, body + _roomier(readings, tool, percent, now)


def tight(
    readings: Readings, tools: tuple[AIToolID, ...], percent: int, now: datetime
) -> tuple[Tight, ...]:
    """The fullest limit of each of these tools that has reached the level."""
    found = []
    for tool, usage in readings:
        known = account_limits.windows(usage, now) if tool in tools else []
        window, used = max(known, key=lambda item: item[1], default=(None, 0.0))
        if window and used >= percent:
            title, body = _describe(readings, tool, usage, window, used, percent, now)
            found.append(Tight(tool=tool, used=int(used), title=title, body=body))
    return tuple(found)


def check(readings: Readings, now: datetime) -> tuple[tuple[UsageAlert, ...], list[UsageAlert]]:
    """Every current warning, and the ones nobody has been told about since the last reset."""
    with _locked() as record:
        percent = record.percent
        if percent is None:
            return (), []
        told = {key: item for key, item in record.told.items() if item.until > now}
        shown: list[UsageAlert] = []
        new: list[UsageAlert] = []
        for tool, usage in readings:
            for window, used in account_limits.windows(usage, now):
                key = _key(tool, window)
                if used < percent:
                    if used < percent - _DIP:
                        told.pop(key, None)
                    continue
                if known := key in told:
                    since = told[key].at
                else:
                    since = now
                    told[key] = Told(until=_until(window, now), at=now)
                title, body = _describe(readings, tool, usage, window, used, percent, now)
                alert = UsageAlert(key=key, at=since, tool=tool, title=title, body=body)
                if not known:
                    new.append(alert)
                if not told[key].dismissed:
                    shown.append(alert)
        if told != record.told:
            # Before the notification. A failed save must not repeat it at every check.
            _save(record.model_copy(update={"told": told}))
        return tuple(shown), new


def _notify(alerts: list[UsageAlert]) -> bool:
    if len(alerts) == 1:
        return desktop.notify(f"WADE · {alerts[0].title}", alerts[0].body)
    text = " ".join(f"{alert.title}." for alert in alerts)
    return desktop.notify(f"WADE · {len(alerts)} limits need your attention", text)


class Watch:
    """Runs inside `wade ui`, and asks the tools nothing until the developer picks a level."""

    def __init__(self, limits: Limits) -> None:
        self.shown: tuple[UsageAlert, ...] = ()
        self._unsent: set[str] = set()  # This desktop refused them. The next check tries again.
        self._limits = limits
        self._lock = threading.Lock()  # A slow check must not bring back a dismissed alert.
        self._next = 0.0

    def tick(self) -> None:
        """The server calls this about twice a second. It must return at once."""
        if time.monotonic() >= self._next:
            self._next = time.monotonic() + EVERY
            threading.Thread(target=self._quietly, daemon=True).start()

    def _quietly(self) -> None:
        # A sign-in problem or a missing tool already shows on the Usage page.
        with suppress(Exception):
            self.check()

    def check(self) -> bool:
        """Whether this check put a notification on this desktop."""
        if level() is None:
            self.shown = ()
            return False
        readings = self._limits.read(_RECENT)
        with self._lock:
            self.shown, new = check(readings, datetime.now(UTC))
            keys = self._unsent | {alert.key for alert in new}
            due = [alert for alert in self.shown if alert.key in keys]
        sent = bool(due) and _notify(due)
        self._unsent = set() if sent else {alert.key for alert in due}
        return sent

    def respond(self, body: bytes) -> AlertSettings | Room:
        try:
            request = REQUEST.validate_json(body)
        except ValidationError:
            raise ConfigError("Choose a level from 1 to 100 percent.") from None
        if isinstance(request, ReadRoom):
            return self._room(request.tools)
        message = ""
        if isinstance(request, SetAlerts):
            message = self._choose(request.percent)
        elif not isinstance(request, ReadAlerts):
            with self._lock:
                dismiss(request.key)
                self.shown = tuple(item for item in self.shown if item.key != request.key)
        return AlertSettings(percent=level(), desktop=desktop.supported(), message=message)

    def _room(self, tools: tuple[AIToolID, ...]) -> Room:
        percent = level()
        if percent is None:
            return Room(percent=None)  # Reading an account starts with the developer's choice.
        readings = self._limits.read(_RECENT)
        return Room(percent=percent, tight=tight(readings, tools, percent, datetime.now(UTC)))

    def _choose(self, percent: int | None) -> str:
        choose(percent)
        if percent is None:
            self.shown = ()
            return "Alerts are off."
        self._next = time.monotonic() + EVERY
        told = False
        with suppress(Exception):
            told = self.check()
        if level() != percent:
            return ""  # Another page chose something else while the tools answered.
        # Proves that notifications reach this desktop before the first real one.
        told = told or desktop.notify(
            "WADE", f"I will tell you when an AI account reaches {percent}% of a limit."
        )
        text = f"WADE will tell you at {percent}%. It checks every 5 minutes while wade ui is open."
        if desktop.supported() and not told:
            text += " This computer refused a test notification, so watch for it in this page."
        return text
