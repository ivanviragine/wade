"""Private calendar settings and availability. Never persist meetings or free times."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from wade.models.availability import Availability, CalendarGrant, DesktopClient, Interval
from wade.providers import google_calendar
from wade.services import approval, personal
from wade.utils import safe_state
from wade.utils.filelock import file_lock

CALENDAR = "calendar.json"
DEFAULT_HOURS = "09:00-17:00"


def _grant() -> CalendarGrant | None:
    try:
        raw = safe_state.read_state_file_strict(Path.home(), personal.PERSONAL, CALENDAR)
        return CalendarGrant.model_validate_json(raw)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
    except ValueError:
        pass
    raise personal.PersonalError(
        "Cannot read the saved calendar connection. Reconnect with wade calendar connect."
    )


def connected() -> bool:
    return _grant() is not None


def client() -> DesktopClient:
    """The saved Google client. Its permission can end while the client stays valid."""
    if grant := _grant():
        return DesktopClient(client_id=grant.client_id, client_secret=grant.client_secret)
    raise personal.PersonalError("No calendar is connected on this computer.")


def desktop(content: bytes) -> DesktopClient:
    """Read the file that Google offers for a Desktop app client."""
    try:
        data = json.loads(content)
        web = "web" in data and "installed" not in data
        if not web:
            return DesktopClient.model_validate(data["installed"])
    except (ValueError, KeyError, TypeError):
        raise personal.PersonalError(
            "Choose the downloaded Google Desktop app JSON file."
        ) from None
    raise personal.PersonalError(
        "This file belongs to a web app. Create a Desktop app client and choose its file."
    )


def _attended() -> None:
    if not approval.can_confirm():
        raise personal.PersonalError(
            "Run wade calendar connect --credentials FILE in a separate terminal."
        )


def _saved() -> bytes | None:
    return safe_state.read_state_file(Path.home(), personal.PERSONAL, CALENDAR)


def _changing() -> AbstractContextManager[None]:
    """The page and a terminal can both work with the connection."""
    path = Path.home() / ".wade" / Path(*personal.PERSONAL) / CALENDAR
    return file_lock(path, create_parent=False)


def connect_file(file: Path, present: Callable[[str | None], None]) -> None:
    _attended()
    try:
        content = file.read_bytes()
    except OSError:
        content = b""
    connect(desktop(content), present)


def connect(client: DesktopClient, present: Callable[[str | None], None]) -> None:
    """`present` gets the link to approve, and then nothing once Google has answered."""
    _attended()
    before = _saved()
    grant = google_calendar.connect(client, present)
    with _changing():
        if _saved() != before:
            # Someone disconnected or connected meanwhile. That decision came last.
            raise personal.PersonalError(
                "The connection changed during this sign-in. Nothing saved. Connect again."
            )
        if not safe_state.atomic_write_state_file(
            Path.home(), personal.PERSONAL, CALENDAR, grant.model_dump_json().encode()
        ):
            raise personal.PersonalError(
                "Cannot store the connection privately under ~/.wade/personal."
            )


def disconnect() -> bool:
    if not approval.confirm_action(
        "Remove the local Google Calendar connection?", "wade calendar disconnect"
    ):
        return False
    with _changing():
        if not safe_state.delete_state_file(Path.home(), personal.PERSONAL, CALENDAR):
            raise personal.PersonalError("No local calendar connection removed.")
    return True


def _hours(hours: str) -> tuple[time, time]:
    try:
        start, end = (datetime.strptime(v, "%H:%M").time() for v in hours.split("-"))
        if start < end:
            return start, end
    except ValueError:
        pass
    raise personal.PersonalError("Give working hours as HH:MM-HH:MM within one day.")


def _free(work: Interval, busy: tuple[Interval, ...]) -> list[Interval]:
    """Subtract the union of busy times. Round inward to full free minutes."""
    result = []
    cursor = work.start
    for meeting in sorted(busy, key=lambda x: x.start):
        if meeting.end <= cursor or meeting.start >= work.end:
            continue
        until = meeting.start.replace(second=0, microsecond=0)
        if until > cursor:
            result.append(Interval(start=cursor, end=until.astimezone()))
        cursor = _ceil_minute(meeting.end).astimezone()
        if cursor >= work.end:
            return result
    if cursor < work.end:
        result.append(Interval(start=cursor, end=work.end))
    return result


def _ceil_minute(value: datetime) -> datetime:
    short = value.replace(second=0, microsecond=0)
    return short if short == value else short + timedelta(minutes=1)


def read(
    start: date,
    *,
    week: bool = False,
    hours: str = DEFAULT_HOURS,
    offline: bool = False,
    now: datetime | None = None,
) -> Availability:
    morning, evening = _hours(hours)
    if offline:
        return Availability(state="offline", gap="Offline. Calendar availability is unknown.")
    now = now or datetime.now(UTC)
    try:
        grant = _grant()
        if not grant:
            return Availability(
                state="disconnected",
                gap=(
                    "Availability unknown. Use wade calendar connect --credentials FILE "
                    "or wade next --minutes N."
                ),
            )
        work = []
        for offset in range(7 if week else 1):
            day = start + timedelta(days=offset)
            if week and day.weekday() >= 5:
                continue
            # Convert each local boundary independently for daylight-saving changes.
            lower = max(datetime.combine(day, morning).astimezone(), _ceil_minute(now).astimezone())
            upper = datetime.combine(day, evening).astimezone()
            if lower < upper:
                work.append(Interval(start=lower, end=upper))
        busy = (
            google_calendar.busy(grant, Interval(start=work[0].start, end=work[-1].end))
            if work
            else ()
        )
    except (google_calendar.CalendarError, personal.PersonalError) as exc:
        return Availability(state="unavailable", gap=str(exc))
    return Availability(
        state="current",
        observed_at=now,
        blocks=tuple(block for window in work for block in _free(window, busy)),
    )
