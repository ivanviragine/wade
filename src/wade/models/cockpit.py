"""Read models for one local cockpit. No execution or confirmation authority."""

from __future__ import annotations

from datetime import date

from pydantic import AwareDatetime

from wade.models.activity import Alias
from wade.models.availability import Availability, Quota
from wade.models.daily import Action, Standup, Work
from wade.models.outcomes import Counts, Review
from wade.models.recipe import Settings


class Card(Settings):
    work: Work
    subject: str
    action: Action | None
    feedback: tuple[str, ...]


class Overview(Settings):
    day: date
    refreshed: AwareDatetime
    offline: bool
    cards: tuple[Card, ...]
    standup: Standup
    availability: Availability
    quota: Quota | None


class ReportRequest(Settings):
    project: Alias


class Report(Settings):
    project: Alias
    at: AwareDatetime
    totals: Counts
    reviews: dict[str, tuple[Review, ...]]
    gaps: tuple[str, ...]
