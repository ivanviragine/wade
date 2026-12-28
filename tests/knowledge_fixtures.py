"""Seed records for testing readback, append and merge independently of owner checks."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from wade.models.knowledge import HistoricalFeedbackEvent
from wade.services.knowledge_store import append_event


def seed_feedback(path: Path, entry: str, direction: Literal["up", "down", "stale"]) -> None:
    event = HistoricalFeedbackEvent(
        event_id=uuid4().hex,
        entry_id=entry,
        direction=direction,
        recorded_at=datetime.now(UTC),
    )
    append_event(path, event.model_dump(mode="json"))
