"""One warning per limit until it resets, from made-up readings of real account shapes."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby.ai_tools import account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, QuotaWindow, UsageStatus

from tests.integration import test_daily
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli
from wade.config.loader import ConfigError
from wade.models.usage_alerts import Room
from wade.services import account_limits, usage_alerts
from wade.services.account_limits import Limits, Readings
from wade.services.cockpit_server import CockpitServer
from wade.utils import desktop
from wade.utils.desktop import notify  # The real one. Every test replaces it on the module.

project = test_daily.project
NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
WEEK = NOW + timedelta(days=3)


@pytest.fixture(autouse=True)
def registered(project: Path) -> None:
    cli("repo", "add", "--as", "demo", "--no-hooks")


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Mock:
    notify = Mock(return_value=True)
    monkeypatch.setattr(desktop, "notify", notify)
    return notify


def window(percent: float | None, **values: object) -> QuotaWindow:
    fields = {"name": "PRIVATE NAME", "window_minutes": 10080, "resets_at": WEEK, "pool_id": "A"}
    return QuotaWindow.model_validate({**fields, "used_percent": percent, **values})


def current_window(percent: float | None, **values: object) -> QuotaWindow:
    """The cockpit reads the real clock. Only tests passing NOW can rely on WEEK."""
    return window(percent, resets_at=datetime.now(UTC) + timedelta(days=2), **values)


def account(*windows: QuotaWindow, status: UsageStatus = UsageStatus.AVAILABLE) -> AccountUsage:
    return AccountUsage(status=status, source="PRIVATE", account_key="PRIVATE", windows=windows)


def readings(codex: float, **others: AccountUsage) -> Readings:
    found = [(AIToolID.CODEX, account(window(codex)))]
    return [*found, *((AIToolID(name), usage) for name, usage in others.items())]


def test_warns_once_per_limit_until_it_resets_or_clearly_drops() -> None:
    assert usage_alerts.check(readings(99), NOW) == ((), [])  # Off until someone picks a level.
    usage_alerts.choose(80)
    assert usage_alerts.check(readings(79.9), NOW) == ((), [])
    shown, new = usage_alerts.check(readings(96.4), NOW)
    assert list(shown) == new and shown[0].title == "Codex is at 96%"
    assert shown[0].body.startswith("Its weekly limit resets Sun 27 Dec at ")
    # A provider can report a slightly different reset each time.
    later = [(AIToolID.CODEX, account(window(97, resets_at=WEEK + timedelta(seconds=2))))]
    shown, new = usage_alerts.check(later, NOW + timedelta(hours=1))
    assert shown and not new
    # Hovering around the level is the same warning. A real drop starts over.
    assert usage_alerts.check(readings(78), NOW) == ((), [])
    assert not usage_alerts.check(readings(81), NOW)[1]
    usage_alerts.check(readings(12), NOW)
    assert usage_alerts.check(readings(81), NOW)[1]
    # An old reading from before the reset says nothing about the new week.
    after = WEEK + timedelta(minutes=1)
    assert usage_alerts.check(readings(100), after) == ((), [])
    fresh = [(AIToolID.CODEX, account(window(100, resets_at=WEEK + timedelta(days=7))))]
    [alert] = usage_alerts.check(fresh, after)[1]
    assert alert.title == "Codex has no quota left"


def test_names_the_model_group_and_only_tools_with_known_room() -> None:
    usage_alerts.choose(80)
    groups = account(
        window(85, name="Gemini Models", window_minutes=None, period="5h", resets_at=None),
        window(5, name="Claude and GPT models", pool_id="B"),
    )
    others = {
        "claude": account(window(55, period="5 hours", window_minutes=None), window(16)),
        "copilot": account(window(None, used=3, limit=10), window(None, unlimited=True)),
        "grok": account(window(75)),  # Too close to the level to recommend.
        "cursor": account(status=UsageStatus.PARTIAL),  # Unknown is not free.
    }
    shown, _ = usage_alerts.check(readings(20, **{"antigravity-cli": groups}, **others), NOW)
    [alert] = shown
    name = account_usage.usage_tool_name
    assert alert.title == f"{name(AIToolID.ANTIGRAVITY_CLI)} is at 85%"
    assert alert.body == (
        "This is its 5-hour limit for Gemini Models. "
        f"Codex, {name(AIToolID.COPILOT)} and {name(AIToolID.CLAUDE)} have more room."
    )


def test_two_open_pages_send_one_notification_and_share_a_dismissal(
    monkeypatch: pytest.MonkeyPatch, sent: Mock
) -> None:
    probe = Mock(return_value=[(AIToolID.CODEX, account(current_window(91)))])
    monkeypatch.setattr(account_usage, "read_account_usage", probe)
    first, second = usage_alerts.Watch(Limits()), usage_alerts.Watch(Limits())
    first.check()
    probe.assert_not_called()  # Nobody asked for alerts, so no account is read.
    chosen = first.respond(b'{"action": "set", "percent": 90}')
    assert chosen.percent == 90 and "90%" in chosen.message
    second.check()
    sent.assert_called_once()
    assert sent.call_args.args[0] == "WADE · Codex is at 91%"
    assert first.shown == second.shown and len(first.shown) == 1
    key = first.shown[0].key
    first.respond(json.dumps({"action": "dismiss", "key": key}).encode())
    second.check()
    assert not first.shown and not second.shown
    assert "PRIVATE" not in (Path.home() / ".wade/personal/usage-alerts.json").read_text()
    assert first.respond(b'{"action": "set", "percent": null}').message == "Alerts are off."
    sent.assert_called_once()


def test_the_page_sets_a_level_and_reads_warnings_with_its_actions(
    monkeypatch: pytest.MonkeyPatch, sent: Mock
) -> None:
    future = datetime.now(UTC) + timedelta(days=2)
    used = [20.0]
    probe = Mock(
        side_effect=lambda _: [(AIToolID.CODEX, account(window(used[0], resets_at=future)))]
    )
    monkeypatch.setattr(account_usage, "read_account_usage", probe)
    monkeypatch.setattr(usage_alerts, "EVERY", 0.2)
    monkeypatch.setattr(usage_alerts, "_RECENT", 0.0)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:

        def ask(**body: object) -> dict[str, object]:
            return tab.post("/api/alerts", json=body).raise_for_status().json()

        assert ask(action="read")["percent"] is None
        assert tab.post("/api/alerts", json={"action": "set", "percent": 0}).status_code == 400
        time.sleep(0.8)
        probe.assert_not_called()
        ask(action="set", percent=80)
        # Nothing is near its limit yet, so this only proves that notifications arrive.
        sent.assert_called_once()
        assert "80%" in sent.call_args.args[1]
        assert not tab.post("/api/jobs", json={}).json()["alerts"]
        used[0] = 88.0
        deadline = time.monotonic() + 10
        while not (alerts := tab.post("/api/jobs", json={}).json()["alerts"]):
            assert time.monotonic() < deadline
            time.sleep(0.1)
        assert alerts[0]["title"] == "Codex is at 88%" and "PRIVATE" not in json.dumps(alerts)
        ask(action="dismiss", key=alerts[0]["key"])
        time.sleep(0.8)
        assert not tab.post("/api/jobs", json={}).json()["alerts"]
        assert sent.call_count == 2
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        calls = probe.call_count
        reply = tab.post("/api/alerts", json={"action": "read"})
        assert reply.status_code == 400 and "online" in reply.json()["message"]
        time.sleep(0.8)
        assert probe.call_count == calls


def test_a_failed_reading_or_unwritable_record_never_notifies(
    monkeypatch: pytest.MonkeyPatch, sent: Mock
) -> None:
    usage_alerts.choose(80)
    watch = usage_alerts.Watch(Limits())
    monkeypatch.setattr(account_usage, "read_account_usage", Mock(side_effect=OSError("PRIVATE")))
    watch._quietly()
    found = [(AIToolID.CODEX, account(current_window(95)))]
    monkeypatch.setattr(account_usage, "read_account_usage", Mock(return_value=found))
    monkeypatch.setattr(usage_alerts.safe_state, "atomic_write_state_file", lambda *_: False)
    watch._quietly()
    sent.assert_not_called()
    assert not watch.shown


def test_the_command_line_shares_the_level() -> None:
    assert "off" in cli("config", "usage-alerts")
    assert "85%" in cli("config", "usage-alerts", "--at", "85")
    assert json.loads(cli("config", "usage-alerts", "--json")) == {"percent": 85}
    assert usage_alerts.level() == 85
    cli("config", "usage-alerts", "--at", "101", ok=False)
    cli("config", "usage-alerts", "--at", "50", "--off", ok=False)
    assert "off" in cli("config", "usage-alerts", "--off")
    (Path.home() / ".wade/personal/usage-alerts.json").write_text('{"percent": "x"}')
    assert "Invalid usage alerts" in cli("config", "usage-alerts", ok=False)


def test_one_reading_serves_every_reader_until_it_is_old(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = Mock(return_value=readings(10))
    monkeypatch.setattr(account_usage, "read_account_usage", probe)
    limits = Limits()
    assert limits.read(60) is limits.read(60)
    assert probe.call_count == 1
    limits.read()
    assert probe.call_count == 2
    [codex] = account_limits.summary([*readings(10), (AIToolID.GROK, missing())], NOW)
    assert codex.name == "Codex" and codex.limits[0].name == "weekly limit"
    assert "PRIVATE" not in codex.model_dump_json()
    assert account_limits.percent(window(None, used=0, limit=10)) == 0
    assert account_limits.percent(window(None, limit=10)) is None


def test_a_launch_hears_only_about_its_own_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    found = [
        (AIToolID.CODEX, account(current_window(97))),
        (AIToolID.CLAUDE, account(current_window(95))),
        (AIToolID.GROK, missing()),
    ]
    probe = Mock(return_value=found)
    monkeypatch.setattr(account_usage, "read_account_usage", probe)
    watch = usage_alerts.Watch(Limits())

    def tight(*tools: str) -> list[tuple[str, int]]:
        body = json.dumps({"action": "room", "tools": tools}).encode()
        reply = watch.respond(body)
        assert isinstance(reply, Room)
        assert "PRIVATE" not in reply.model_dump_json()
        return [(item.tool, item.used) for item in reply.tight]

    # Nobody chose a level, so opening a launch reads no account.
    assert tight("codex", "grok") == [] and not probe.called
    usage_alerts.choose(80)
    assert tight("codex", "grok") == [("codex", 97)]
    assert tight("grok") == [] and watch.shown == ()
    usage_alerts.choose(96)
    assert tight("claude", "codex") == [("codex", 97)]
    assert probe.call_count == 1
    with pytest.raises(ConfigError):
        watch.respond(b'{"action": "room", "tools": ["sh"]}')


def missing() -> AccountUsage:
    return account(status=UsageStatus.NOT_INSTALLED)


def test_notification_text_never_becomes_a_script(monkeypatch: pytest.MonkeyPatch) -> None:
    run = Mock()
    monkeypatch.setattr(desktop, "run", run)
    title, body = 'Codex" & (do shell script "id")', "-e quit"
    monkeypatch.setattr(sys, "platform", "darwin")
    assert notify(title, body)
    command = run.call_args.args[0]
    assert command[0] == "osascript" and command[-2:] == [title, body]
    assert all(title not in part and body not in part for part in command[:-2])
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(desktop.shutil, "which", lambda _: "/usr/bin/notify-send")
    assert notify(title, body)
    assert run.call_args.args[0][-3:] == ["--", title, body]
    run.side_effect = subprocess.TimeoutExpired("notify-send", 10)
    assert not notify(title, body)
    monkeypatch.setattr(desktop.shutil, "which", lambda _: None)
    assert not desktop.supported() and not notify(title, body)


def test_a_limit_for_one_model_never_reads_as_the_whole_account() -> None:
    usage_alerts.choose(80)
    claude = account(
        window(20, name="Current week (all models)"),
        window(100, name="Current week (Opus)", window_id="opus"),
        window(5, name="Current session", window_minutes=300),
    )
    [alert] = usage_alerts.check([(AIToolID.CLAUDE, claude)], NOW)[0]
    assert alert.title == "Claude Code has no quota left for Opus"
    assert alert.body.startswith("Its weekly limit for Opus resets ")
    names = [
        limit.name for limit in account_limits.summary([(AIToolID.CLAUDE, claude)], NOW)[0].limits
    ]
    assert names == ["weekly limit for all models", "weekly limit for Opus", "5-hour limit"]


def test_a_nameless_model_group_keeps_its_id_private() -> None:
    usage_alerts.choose(80)
    groups = (
        window(10, name="codex", pool_id="codex"),
        window(90, name="PRIVATE_ID", pool_id="PRIVATE_ID"),
    )
    codex = account(*groups).model_copy(update={"source": "codex-app-server"})
    [alert] = usage_alerts.check([(AIToolID.CODEX, codex)], NOW)[0]
    assert "PRIVATE" not in alert.title + alert.body
    assert "for a model group without a name" in alert.body


def test_a_partial_reading_is_never_recommended() -> None:
    usage_alerts.choose(80)
    partial = account(window(5), status=UsageStatus.PARTIAL)
    [alert] = usage_alerts.check(readings(90, claude=partial), NOW)[0]
    assert "more room" not in alert.body


def test_a_reset_day_without_a_time_warns_once_until_it_passes() -> None:
    usage_alerts.choose(80)
    monthly = account(window(92, resets_at=None, reset_label="2027-01-01", window_minutes=None))
    found = [(AIToolID.COPILOT, monthly)]
    [alert] = usage_alerts.check(found, NOW)[1]
    assert "resets on 1 Jan" in alert.body
    for days in (1, 3, 7):
        shown, new = usage_alerts.check(found, NOW + timedelta(days=days))
        assert shown and not new
    assert usage_alerts.check(found, NOW + timedelta(days=9))[1]


def test_each_warning_about_the_same_limit_is_its_own() -> None:
    usage_alerts.choose(80)
    [first] = usage_alerts.check(readings(90), NOW)[0]
    [again] = usage_alerts.check(readings(91), NOW + timedelta(hours=1))[0]
    assert (first.key, first.at) == (again.key, again.at)
    usage_alerts.check(readings(10), NOW + timedelta(hours=2))
    [later] = usage_alerts.check(readings(90), NOW + timedelta(hours=3))[0]
    assert later.key == first.key and later.at != first.at


def test_a_refused_notification_is_sent_at_a_later_check(
    monkeypatch: pytest.MonkeyPatch, sent: Mock
) -> None:
    probe = Mock(return_value=[(AIToolID.CODEX, account(current_window(91)))])
    monkeypatch.setattr(account_usage, "read_account_usage", probe)
    monkeypatch.setattr(desktop, "supported", lambda: True)
    sent.return_value = False
    watch = usage_alerts.Watch(Limits())
    chosen = watch.respond(b'{"action": "set", "percent": 90}')
    assert "refused a test notification" in chosen.message
    assert sent.call_args_list[0].args[0] == "WADE · Codex is at 91%"
    sent.reset_mock()
    sent.return_value = True
    assert watch.check()
    sent.assert_called_once()
    assert not watch.check()
    sent.assert_called_once()


def test_a_level_changed_elsewhere_sends_no_late_confirmation(
    monkeypatch: pytest.MonkeyPatch, sent: Mock
) -> None:
    def slow(_: object) -> Readings:
        usage_alerts.choose(None)  # Another page picks Off while the tools answer.
        return readings(10)

    monkeypatch.setattr(account_usage, "read_account_usage", slow)
    chosen = usage_alerts.Watch(Limits()).respond(b'{"action": "set", "percent": 90}')
    assert chosen.percent is None and "90%" not in chosen.message
    sent.assert_not_called()
