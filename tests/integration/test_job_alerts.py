"""Notifications about actions, and the page choices that decide about them."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby import api

from tests.integration import test_daily, test_jobs
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git
from tests.integration.test_jobs import Page, reload, until
from wade.models.job import Job
from wade.models.page import PageChange, PageSettings
from wade.services import cockpit, daily, job_alerts, job_views, jobs, page_settings
from wade.services.cockpit_server import CockpitServer
from wade.services.job_alerts import Watch
from wade.utils import desktop, safe_state

host = test_jobs.host
page = test_jobs.page
start = test_jobs.start
project = test_daily.project
TAB, OTHER = "a" * 32, "b" * 32
posix = pytest.mark.skipif(not api.pty_supported(), reason="Jobs need a POSIX terminal")


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Mock:
    notify = Mock(return_value=True)
    monkeypatch.setattr(desktop, "notify", notify)
    monkeypatch.setattr(desktop, "supported", lambda: True)
    return notify


@posix
def test_an_unwatched_question_and_its_end_are_told_once(
    page: Page, start: Callable[..., Job], sent: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.monotonic()
    watch, twin = Watch("client"), Watch("client")
    for server in (watch, twin):
        server.check(now)
    job = start("ask")
    question = until(lambda: reload(job).question)
    watch.check(now)
    twin.check(now)
    sent.assert_not_called()  # A page elsewhere may still show it.
    watch.check(now + 5)
    twin.check(now + 5)
    title, body = sent.call_args.args
    assert sent.call_count == 1 and title == "WADE needs your answer"
    assert job.subject in body and question.text not in body
    watch.check(now + 60)
    assert sent.call_count == 1

    # Pressing Stop is no news. A failure is.
    view = next(v for v in job_views.recent("client").jobs if v.id == job.id)
    ended = view.model_copy(update={"live": False, "question": None, "message": "Out of disk."})
    for number, (state, unfinished, title) in enumerate(
        (
            ("stopped", False, None),
            ("done", False, f"WADE · {view.label} finished"),
            ("done", True, f"WADE · {view.label} paused"),
            ("failed", False, f"WADE · {view.label} failed"),
        )
    ):
        sent.reset_mock()
        end = ended.model_copy(
            update={"id": f"{number}" * 32, "state": state, "unfinished": unfinished}
        )
        monkeypatch.setattr(job_views, "recent", lambda _, end=end: Mock(jobs=(end,)))
        watch.check(now + 100)
        watch.check(now + 105)
        assert [call.args[0] for call in sent.call_args_list] == ([title] if title else [])
    old = ended.model_copy(
        update={"id": "9" * 32, "state": "failed", "updated": view.updated - timedelta(hours=1)}
    )
    monkeypatch.setattr(job_views, "recent", lambda _: Mock(jobs=(old,)))
    sent.reset_mock()
    watch.check(now + 200)
    watch.check(now + 205)
    sent.assert_not_called()


@posix
def test_a_watched_page_or_a_switch_keeps_the_desktop_quiet(
    page: Page, start: Callable[..., Job], sent: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [time.monotonic()]
    monkeypatch.setattr(job_alerts, "time", Mock(monotonic=lambda: now[0]))
    watch, twin = Watch("client"), Watch("client")
    for server in (watch, twin):
        server.check(now[0])
    watch.look(TAB, True)
    watch.look(OTHER, False)  # A second tab in the background changes nothing.
    first = start("ask")
    until(lambda: reload(first).question)
    twin.check(now[0])
    watch.check(now[0])
    twin.check(now[0] + 5)
    sent.assert_not_called()  # One page showed it, so no other server repeats it.

    page_settings.change(PageChange(notify=False))
    watch.look(TAB, False)
    second = start("ask")
    until(lambda: reload(second).question)
    watch.check(now[0])
    watch.check(now[0] + 5)
    sent.assert_not_called()

    page_settings.change(PageChange(notify=True))
    watch.look(TAB, True)
    now[0] += 13  # A closed tab says nothing more.
    for job in (first, second):
        jobs.request(reload(job), "stop")
        until(lambda job=job: not jobs.live(reload(job)))
    third, fourth = start("ask"), start("ask")
    until(lambda: reload(third).question and reload(fourth).question)
    watch.check(now[0])
    watch.check(now[0] + 5)
    assert sent.call_args.args[0] == "2 WADE actions need a look"


def test_two_tabs_can_change_different_choices(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    both, read = threading.Barrier(2), page_settings.load

    def load() -> PageSettings:
        found = read()
        with suppress(threading.BrokenBarrierError):
            both.wait(timeout=0.5)  # Without a lock, both read before either writes.
        return found

    monkeypatch.setattr(page_settings, "load", load)
    wishes = (PageChange(theme="dark"), PageChange(notify=False))
    tabs = [threading.Thread(target=page_settings.change, args=(wish,)) for wish in wishes]
    for tab in tabs:
        tab.start()
    for tab in tabs:
        tab.join()
    assert read() == PageSettings(theme="dark", notify=False)


def test_page_choices_survive_a_new_address_and_a_damaged_file(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(desktop, "supported", lambda: True)
    cli("repo", "add", "--as", "only", "--no-hooks")
    for palette in ("system", "dark"):
        with CockpitServer("only", offline=True, quota=None) as ui, browser(ui) as tab:
            assert f'data-palette="{palette}" data-notify="on"' in tab.get("/").text
            assert tab.post("/api/page", json={"theme": "purple"}).status_code == 400
            tab.post("/api/page", json={"theme": "dark"}).raise_for_status()
    saved = page_settings.change(PageChange(notify=False))
    assert (saved.theme, saved.notify) == ("dark", False)
    assert b'data-notify="off"' in page_settings.dress(b'<html lang="en">')
    monkeypatch.setattr(desktop, "supported", lambda: False)
    assert b'data-notify="none"' in page_settings.dress(b'<html lang="en">')
    (Path.home() / ".wade/personal/page.json").write_text('{"theme": 3}')
    assert page_settings.load().theme == "system"
    monkeypatch.setattr(safe_state, "atomic_write_state_file", lambda *_: False)
    with pytest.raises(ValueError, match="Cannot save"):
        page_settings.change(PageChange(theme="light"))


def test_the_first_drawing_uses_what_this_computer_knows(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "only", "--no-hooks")
    asked = test_daily.github(monkeypatch, [test_daily.pull(title="Known before")])
    cockpit.overview("only", offline=False, quota=None)
    asked.reset_mock()
    with CockpitServer("only", offline=False, quota=None) as ui, browser(ui) as tab:
        quick = tab.post("/api/today", json={"saved": True}).raise_for_status().json()
        asked.assert_not_called()
        assert quick["saved"] and not quick["offline"]
        assert "Known before" in str(quick["cards"])
        assert not tab.post("/api/today").raise_for_status().json()["saved"]
        asked.assert_called()
        full = ui.view
        assert tab.post("/api/today", json={"saved": True}).json()["saved"]
        assert ui.view is full
    with CockpitServer("only", offline=True, quota=None) as ui, browser(ui) as tab:
        assert not tab.post("/api/today", json={"saved": True}).json()["saved"]


def test_past_days_reach_back_to_the_last_working_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monday = date(2026, 12, 21)
    monkeypatch.setattr(cockpit, "date", Mock(today=lambda: monday))
    worked = {date(2026, 12, 20), date(2026, 12, 18), date(2026, 12, 17)}
    collect = Mock(side_effect=lambda repo, day, offline: day if offline else None)
    monkeypatch.setattr(daily, "collect", collect)
    line = cockpit.daily_views.ReportLine(text="Fixed it", evidence=())
    monkeypatch.setattr(
        cockpit.daily_views,
        "standup",
        lambda day, plans: Mock(observed=(line,) if day in worked else ()),
    )
    # Sunday's work belongs to this standup too. Thursday was in the last one.
    assert [d.day.day for d in cockpit.past_days("only").days] == [18, 20]
    worked.clear()
    assert not cockpit.past_days("only").days and collect.call_count == 3 + 7
