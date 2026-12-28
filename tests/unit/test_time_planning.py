"""Quota evidence and estimate uncertainty must survive scheduling."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from crossby import api

from wade.providers.daily import estimate_minutes
from wade.services import time_planning


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (("estimate: 15m", "estimate:15M"), 15),
        (("estimate:60m", "estimate:1H"), 60),
        (("estimate:1h", "estimate:30m"), None),
        (("estimate:0m", "complexity:easy", "estimate:low", "private:15m"), None),
    ],
)
def test_honor_only_unambiguous_estimates(labels: tuple[str, ...], expected: int | None) -> None:
    assert estimate_minutes(labels) == expected


@pytest.mark.parametrize("stale", [False, True])
def test_unbound_readings_are_context_only(monkeypatch: pytest.MonkeyPatch, stale: bool) -> None:
    def preview(
        specs: list[api.CapacityTarget], *, estimate_runs: bool
    ) -> list[api.CapacityPreview]:
        return [
            api.CapacityPreview(
                target=specs[0],
                status="stale" if stale else "unknown",
                usage_status=api.UsageStatus.AVAILABLE,
                unbound_windows=(
                    api.QuotaWindow(name="Current session", used_percent=46, pool_id="private"),
                ),
            )
        ]

    monkeypatch.setattr(api, "preview_capacity", Mock(side_effect=preview))
    data = time_planning.quota("claude/claude-opus-5.5", offline=False)
    assert not data.windows and data.state == ("stale" if stale else "unknown")
    assert [entry.used_percent for entry in data.readings] == ([] if stale else [46])
    assert "private" not in data.model_dump_json()
