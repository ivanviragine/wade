"""One reader for AI account limits, shared by Usage, the chat and the warnings."""

from __future__ import annotations

import re
import threading
import time
from datetime import date, datetime

from crossby.ai_tools import account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, QuotaWindow, UsageStatus

from wade.models.ask_chat import Limit, ToolLimits

Readings = list[tuple[AIToolID, AccountUsage]]
_PART = re.compile(r"\(([^()]+)\)$")
_SPAN = re.compile(r"(\d+)\s*(h|hours?|d|days?)")


class Limits:
    """The same readings as `crossby usage`. Each asks the installed tools and takes seconds."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._at = 0.0
        self._readings: Readings | None = None

    def read(self, max_age: float = 0) -> Readings:
        with self._lock:
            if self._readings is None or time.monotonic() - self._at >= max_age:
                self._readings = account_usage.read_account_usage(account_usage.USAGE_TOOLS)
                self._at = time.monotonic()
            return self._readings


def percent(window: QuotaWindow) -> float | None:
    if window.unlimited:
        return None
    if window.used_percent is not None:
        return window.used_percent
    if window.used is None or not window.limit:
        return None
    return float(window.used / window.limit * 100)


def windows(usage: AccountUsage, now: datetime) -> list[tuple[QuotaWindow, float]]:
    """Known limits only. A window that has reset since says nothing about the current one."""
    return [
        (window, level)
        for window in usage.windows
        if (level := percent(window)) is not None
        and not (window.resets_at and window.resets_at <= now)
    ]


def _span(window: QuotaWindow) -> str:
    period = (window.period or "").lower()
    minutes = window.window_minutes
    if not minutes and (match := _SPAN.fullmatch(period)):
        minutes = int(match[1]) * (60 if match[2].startswith("h") else 1440)
    if not minutes:
        return period if period in ("daily", "weekly", "monthly") else ""
    if named := {1440: "daily", 10080: "weekly"}.get(minutes):
        return named
    if minutes % 1440 == 0:
        return f"{minutes // 1440}-day"
    return f"{minutes // 60}-hour" if minutes % 60 == 0 else f"{minutes}-minute"


def _group(usage: AccountUsage, window: QuotaWindow) -> str:
    """What a limit covers when the account has several of them. Empty for the only one."""
    alike = {item.name for item in usage.windows if _span(item) == _span(window)}
    if len({item.pool_id for item in usage.windows}) < 2 and len(alike) < 2:
        return ""
    if usage.source.startswith("codex") and window.name == window.pool_id:
        # Codex names some groups only by their ID, which is nobody else's business.
        return "" if window.pool_id == "codex" else "a model group without a name"
    # Claude Code says "Current week (Opus)".
    return match[1] if (match := _PART.search(window.name)) else window.name


def label(usage: AccountUsage, window: QuotaWindow) -> str:
    """Name the model group only when the account has several."""
    text = f"{_span(window)} limit".strip()
    group = _group(usage, window)
    return f"{text} for {group}" if group else text


def only_for(usage: AccountUsage, window: QuotaWindow) -> str:
    """The part of the account that this limit stops. Empty when it stops everything."""
    group = _group(usage, window)
    return "" if group == "all models" else group


def reset_day(window: QuotaWindow) -> date | None:
    """Some providers give the day of a reset and no time."""
    try:
        return date.fromisoformat(window.reset_label or "")
    except ValueError:
        return None


def summary(readings: Readings, now: datetime) -> tuple[ToolLimits, ...]:
    """What the assistant may read. Leave out plans, charges and every provider ID."""
    return tuple(
        ToolLimits(
            tool=tool,
            name=account_usage.usage_tool_name(tool),
            status=usage.status,
            limits=tuple(
                Limit(
                    name=label(usage, window),
                    used_percent=round(level, 1),
                    resets_at=window.resets_at,
                )
                for window, level in windows(usage, now)
            ),
        )
        for tool, usage in readings
        if usage.status != UsageStatus.NOT_INSTALLED
    )
