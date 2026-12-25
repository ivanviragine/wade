"""Where a task belongs on Today."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from wade.models.config import ProviderID
from wade.models.continuity import TaskKey
from wade.models.daily import TaskFact, Work
from wade.services import daily_views, standing

TODAY = date(2026, 7, 1)


@pytest.mark.parametrize(
    ("task", "work", "expected"),
    [
        ({}, {}, "todo"),
        ({"blocked": True}, {}, "todo"),
        ({"blocked": None}, {}, "todo"),
        ({"due": TODAY}, {}, "you"),
        ({"due": TODAY, "blocked": True}, {}, "todo"),
        ({"closed": True}, {}, "done"),
        ({}, {"suggestion": "In Review", "status_mode": "suggest"}, "you"),
        ({}, {"suggestion": "In Review", "status_mode": "automatic"}, "todo"),
    ],
)
def test_a_task_waits_for_the_developer_only_when_they_must_act(
    task: dict[str, Any], work: dict[str, Any], expected: str
) -> None:
    key = TaskKey(provider=ProviderID.GITHUB, scope="acme/client", task_id="42")
    fact = TaskFact(
        **{
            "key": key,
            "title": "Duplicate retries",
            "status": "open",
            "closed": False,
            "observed_at": datetime.now(UTC),
            "assigned": True,
            **task,
        }
    )
    row = Work(project="client", task=fact, **work)
    action = next(iter(daily_views.actions((row,), TODAY)), None)
    assert standing.group(row, action, ended=False) == expected
    assert standing.track(row, lambda _: []) == ()
