"""Daily priorities, time filters and read-only planning from the CLI."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from crossby import api

from tests.integration import test_daily
from tests.integration.test_daily import ORIGIN, cli, git, github, result
from wade.models.availability import Availability, CalendarGrant, Interval
from wade.providers import google_calendar
from wade.services import availability

project = test_daily.project


def issue(number: int, title: str, *labels: str, blocked: bool = False) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "url": f"{ORIGIN}/issues/{number}",
        "state": "OPEN",
        "labels": {"nodes": [{"name": label} for label in labels]},
        "assignees": {"nodes": [{"login": "dev"}]},
        "blockedBy": {"nodes": [{"state": "OPEN"}] if blocked else []},
    }


def priorities(monkeypatch: pytest.MonkeyPatch) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    github(
        monkeypatch,
        [],
        [
            issue(42, "Payment rollback", "urgent", "estimate:2h"),
            issue(43, "Logs", "estimate:30m"),
            issue(44, "Blocked", "estimate:5m", blocked=True),
            issue(45, "Unestimated", "complexity:easy"),
        ],
    )


def test_short_breaks_leave_dependencies_and_unknown_time_visible(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    priorities(monkeypatch)
    first = result("today")["attention"][0]
    assert result("next")["action"] == first
    assert first["task"]["task_id"] == "42" and first["estimate_minutes"] == 120
    short = result("next", "--minutes", "30")
    assert short["action"]["task"]["task_id"] == "43"
    assert short["unknown_estimates"] == 1 and short["blocked"] == 1
    assert result("next", "--minutes", "5")["action"] is None
    assert "unknown" in cli("next", "--minutes", "5").lower()
    assert "30 min" in cli("next", "--minutes", "30")
    cli("next", "--minutes", "0", ok=False)
    assert result("today")["attention"][0] == first


def test_disconnected_calendar_does_not_invent_free_time_or_commitments(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    priorities(monkeypatch)
    assert "disconnected" in cli("calendar", "status").lower()
    assert result("next", "--free")["action"] is None
    for command in ("day-plan", "week-plan"):
        plan = result(command)
        assert plan["available_minutes"] is None and plan["overcommitted_minutes"] is None
        assert plan["requested_minutes"] == 150 and plan["scheduled"] == []
        assert len(plan["remaining"]) == 4
        assert "wade calendar connect" in cli(command)
    assert result("standup")["plans"] == []
    assert result("standup", "--plan", "Investigate")["plans"] == ["Investigate"]


def test_markdown_estimates_and_opaque_ids_are_local(project: Path) -> None:
    tasks = project / "tasks.md"
    tasks.write_text("## #001 Keep zeros\n\n<!-- wade\nstate: open\nlabels: estimate:15m\n-->\n\n")
    before = tasks.read_bytes()
    cli("repo", "add", "--provider", "markdown", "--tasks-file", "tasks.md")
    selected = result("next", "--offline", "--minutes", "15")["action"]
    assert selected["task"]["task_id"] == "001" and selected["estimate_minutes"] == 15
    assert tasks.read_bytes() == before


def test_week_has_separate_focus_blocks_and_a_busy_day_stays_busy(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    priorities(monkeypatch)
    monday = date(2035, 1, 1)
    grant = CalendarGrant(client_id="local", client_secret="private", refresh_token="refresh")
    monkeypatch.setattr(availability, "_grant", lambda: grant)

    def blocks(_grant: CalendarGrant, period: Interval) -> tuple[Interval, ...]:
        start = period.start
        assert start.date() == monday and (period.end.date() - monday).days in (0, 4)
        return (
            Interval(start=start + timedelta(minutes=45), end=start + timedelta(hours=2)),
            Interval(start=start + timedelta(minutes=20), end=start + timedelta(minutes=55)),
        )

    busy = Mock(side_effect=blocks)
    monkeypatch.setattr(google_calendar, "busy", busy)
    args = ("--date", str(monday), "--hours", "09:00-12:00")
    day = result("day-plan", *args)
    assert day["available_minutes"] == 80 and day["overcommitted_minutes"] == 70
    assert [item["action"]["task"]["task_id"] for item in day["scheduled"]] == ["43"]
    assert day["scheduled"][0]["slot"]["start"].startswith("2035-01-01T11:00")
    assert {row["reason"] for row in day["remaining"]} == {
        "blocked",
        "no estimate for this action",
        "no continuous block",
    }
    assert "Overcommitted by 70 min" in cli("day-plan", *args)
    week = result("week-plan", *args)
    assert busy.call_count == 3 and week["available_minutes"] == 800
    assert week["overcommitted_minutes"] == 0 and week["requested_minutes"] == 150
    slots = week["scheduled"]
    assert [item["action"]["task"]["task_id"] for item in slots] == ["43", "42"]
    assert slots[-1]["slot"]["start"].startswith("2035-01-02T09:00")
    assert result("standup")["plans"] == []
    busy.side_effect = lambda _grant, period: (period,)
    full = result("day-plan", *args)
    assert full["available_minutes"] == 0 and full["overcommitted_minutes"] == 150
    assert full["scheduled"] == []
    before = busy.call_count
    assert result("week-plan", *args, "--offline")["available_minutes"] is None
    assert busy.call_count == before
    assert "working hours" in cli("day-plan", "--hours", "17:00-09:00", ok=False)


def test_fragmented_time_does_not_fit_by_adding_up_a_day(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    priorities(monkeypatch)
    start = datetime.now().astimezone().replace(hour=10, minute=0, second=0, microsecond=0)
    windows = tuple(
        Interval(start=start + timedelta(hours=n), end=start + timedelta(hours=n, minutes=45))
        for n in range(4)
    )
    monkeypatch.setattr(
        availability,
        "read",
        lambda *a, **k: Availability(state="current", blocks=windows, observed_at=start),
    )
    report = result("day-plan")
    assert report["available_minutes"] == 180 and not report["overcommitted_minutes"]
    assert report["remaining"][0]["reason"] == "no continuous block"
    assert report["remaining"][0]["action"]["task"]["task_id"] == "42"
    choice = result("next", "--free")
    assert choice["minutes"] == 45 and choice["action"]["task"]["task_id"] == "43"
    assert result("next", "--free", "--minutes", "15")["action"] is None


def test_crossby_capacity_is_advisory_and_offline_private(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    priorities(monkeypatch)
    expected = result("next")["action"]
    target = "claude/claude-opus-5.5"
    window = api.CapacityWindow(
        reading=api.QuotaWindow(name="Session", used_percent=100),
        pool_key="private-account",
        window_id="private-id",
        account_verified=True,
        stable_pool=True,
        can_measure_account_delta=True,
        remaining_percent=0,
    )

    def probe(specs: list[api.CapacityTarget], *, estimate_runs: bool) -> list[api.CapacityPreview]:
        (spec,) = specs
        assert not estimate_runs and spec.working_dir == project.resolve()
        return [api.CapacityPreview(target=spec, status="available", windows=(window,))]

    check = Mock(side_effect=probe)
    monkeypatch.setattr(api, "preview_capacity", check)
    monkeypatch.setattr(api, "ask", lambda *a, **k: pytest.fail("read ran inference"))
    assert result("next", "--quota", target, "--offline")["quota"]["state"] == "offline"
    assert not check.called
    data = result("next", "--quota", target)
    assert data["action"] == expected and data["quota"]["windows"][0]["remaining_percent"] == 0
    assert "private-" not in str(data)
    assert "0% remaining" in cli("next", "--quota", target)
    check.side_effect = RuntimeError("private-diagnostic")
    missing = result("next", "--quota", target)
    assert missing["action"] == expected and missing["quota"]["state"] == "unknown"
    assert missing["quota"]["windows"] == [] and "private-" not in str(missing)
    assert "TOOL/MODEL" in cli("next", "--quota", "invalid", ok=False)


def test_clickup_native_duration_is_rounded_up_and_wins_over_a_tag(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_daily.connect()
    client = test_daily.clickup(monkeypatch)
    reply = client("/api/v2/list/list/task", timeout=1)
    reply["tasks"][0].update(time_estimate=600001, tags=[{"name": "estimate:2h"}])
    assert result("next", "--minutes", "10")["action"] is None
    found = result("next", "--minutes", "11")["action"]
    assert found["estimate_minutes"] == 11 and found["task"]["task_id"] == "86Ab"


@pytest.mark.parametrize("state", ["OPEN", "MERGED"])
def test_delivered_pr_with_open_tracker_does_not_spend_the_task_estimate_again(
    project: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    pr = test_daily.pull(
        state=state,
        mergedAt=datetime.now().astimezone().isoformat() if state == "MERGED" else None,
        closingIssuesReferences={
            "nodes": [{"number": 42, "repository": {"nameWithOwner": "Acme/Client"}}]
        },
    )
    github(monkeypatch, [pr], [issue(42, "Payment rollback", "estimate:2h")])
    out = result("day-plan")
    assert out["requested_minutes"] == 0, out["remaining"]
    assert out["remaining"][0]["reason"] == "no estimate for this action"
    assert result("next", "--minutes", "120")["action"] is None
    if state == "MERGED":
        assert "merged" in cli("today")


def test_an_explicit_budget_survives_a_missing_calendar(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    priorities(monkeypatch)
    for extra in ((), ("--offline",)):
        choice = result("next", "--free", "--minutes", "30", *extra)
        assert choice["availability"]["state"] in ("offline", "disconnected")
        assert choice["action"] and choice["action"]["task"]["task_id"] == "43"
        assert "30 min budget" in cli("next", "--free", "--minutes", "30", *extra)
    assert result("next", "--free", "--offline")["action"] is None


def test_in_progress_suggestion_does_not_prevent_scheduling_the_underlying_task(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_daily.connect()
    client = test_daily.clickup(monkeypatch)
    client("/api/v2/list/list/task", timeout=1)["tasks"][0]["time_estimate"] = 900_000
    cli("link", "86Ab")
    (project / "retry.py").write_text("fix")
    assert result("status")["work"][0]["suggestion"] == "In Progress"
    assert result("day-plan")["requested_minutes"] == 15
    assert result("next", "--minutes", "15")["action"]["task"]["task_id"] == "86Ab"


def test_an_unresolved_prerequisite_is_not_a_missing_estimate(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    task = issue(42, "Check dependency", "estimate:10m")
    task["blockedBy"]["pageInfo"] = {"hasNextPage": True}
    github(monkeypatch, [], [task])
    report = result("day-plan")
    assert report["remaining"][0]["reason"] == "unverified prerequisites"
    assert not report["requested_minutes"]
    choice = result("next", "--minutes", "30")
    assert not choice["action"] and choice["unknown_estimates"] == 0
    assert "prerequisite" in cli("next", "--minutes", "30")


def test_empty_scoped_day_probes_the_named_project_and_keeps_unlimited_windows(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "demo")
    monkeypatch.chdir(project.parent)

    def preview(
        specs: list[api.CapacityTarget], *, estimate_runs: bool
    ) -> list[api.CapacityPreview]:
        return [
            api.CapacityPreview(
                target=specs[0],
                status="available",
                windows=(
                    api.CapacityWindow(
                        reading=api.QuotaWindow(name="Included", unlimited=True),
                        account_verified=True,
                        stable_pool=True,
                        pool_key="hidden",
                        window_id="hidden",
                        can_measure_account_delta=False,
                    ),
                ),
            )
        ]

    probe = Mock(side_effect=preview)
    monkeypatch.setattr(api, "preview_capacity", probe)
    args = ("next", "--repo", "demo", "--quota", "codex/gpt-5")
    data = result(*args)
    assert not data["action"]
    assert probe.call_args.args[0][0].working_dir == project.resolve()
    assert data["quota"]["windows"][0]["unlimited"] and "unlimited" in cli(*args).lower()


def test_custom_working_hours_agree_for_next_and_the_day(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    priorities(monkeypatch)
    start = datetime.now().astimezone().replace(hour=19, minute=0, second=0, microsecond=0)
    read = Mock(
        return_value=Availability(
            state="current", blocks=(Interval(start=start, end=start + timedelta(hours=1)),)
        )
    )
    monkeypatch.setattr(availability, "read", read)
    for cmd in (("next", "--free"), ("day-plan",)):
        result(*cmd, "--hours", "19:00-20:00")
        assert read.call_args.kwargs["hours"] == "19:00-20:00"
