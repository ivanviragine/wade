"""Private calendar connection and the limited evidence used by the daily views."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class DesktopClient(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    client_id: str = Field(min_length=1, repr=False)
    client_secret: str = Field(min_length=1, repr=False)


class CalendarGrant(DesktopClient):
    refresh_token: str = Field(min_length=1, repr=False)


class Interval(BaseModel):
    model_config = ConfigDict(frozen=True)

    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if self.start.timestamp() >= self.end.timestamp():
            raise ValueError("Empty calendar interval")
        return self

    @property
    def minutes(self) -> int:
        return int((self.end.timestamp() - self.start.timestamp()) // 60)


class Availability(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: Literal["Google Calendar"] = "Google Calendar"
    state: Literal["current", "offline", "disconnected", "unavailable"]
    observed_at: AwareDatetime | None = None
    blocks: tuple[Interval, ...] = ()
    gap: str | None = None


class QuotaWindow(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    unlimited: bool = False
    remaining_percent: float | None = None
    remaining_requests: int | None = None
    resets_at: AwareDatetime | None = None


class UsageReading(BaseModel):
    """Provider context that cannot establish a specific model's capacity."""

    model_config = ConfigDict(frozen=True)

    name: str
    used_percent: float
    resets_at: AwareDatetime | None = None


class Quota(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: Literal["Crossby"] = "Crossby"
    target: str
    state: Literal["available", "partial", "unknown", "stale", "offline"]
    observed_at: AwareDatetime | None = None
    windows: tuple[QuotaWindow, ...] = ()
    readings: tuple[UsageReading, ...] = ()
