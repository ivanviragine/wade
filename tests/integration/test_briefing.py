"""Tips and the summary of an absence. They come from checked facts and stay on this computer."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from crossby import api

from tests.integration import test_daily, test_jobs, test_work_page
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, files, git, github, link_github_issue, pull
from tests.integration.test_delivery import Host
from tests.integration.test_jobs import until
from tests.integration.test_pr_coordination import GitHub, deliver
from wade.models.brief import Brief
from wade.models.job import Job
from wade.services import briefing, cockpit, job_views, jobs, visits
from wade.services.cockpit_server import CockpitServer

project = test_daily.project
host = test_jobs.host
start = test_jobs.start
site = test_work_page.site
act = test_work_page.act

NOW = datetime.now(UTC)


def ago(**time: float) -> str:
    return (NOW - timedelta(**time)).isoformat()


def closes(number: int) -> dict[str, Any]:
    return {"nodes": [{"number": number, "repository": {"nameWithOwner": "Acme/Client"}}]}


def changed(*paths: str, more: bool = False) -> dict[str, Any]:
    return {"nodes": [{"path": path} for path in paths], "pageInfo": {"hasNextPage": more}}


def read(away: tuple[datetime, datetime] | None = None) -> Brief:
    view = cockpit.overview(None, offline=False, quota=None)
    running = job_views.recent(None).jobs
    return briefing.brief(
        view.cards, running, hidden=visits.dismissed(), absence=away, now=datetime.now(UTC)
    )


@pytest.mark.parametrize("reference", ["native", "text", "linked"])
def test_a_merge_by_anyone_says_which_task_can_start(
    project: Path, monkeypatch: pytest.MonkeyPatch, reference: str
) -> None:
    issue = link_github_issue(monkeypatch)
    number = 42 if reference == "linked" else 41
    before = {"number": number, "state": "CLOSED", "repository": {"nameWithOwner": "Acme/Client"}}
    waiting = {**issue, "number": 43, "title": "Retry queue"}
    if reference == "native":
        waiting["blockedBy"] = {"nodes": [before]}
    else:
        waiting["body"] = f"**Depends on:** #{number}"
    url = f"{test_daily.ORIGIN}/issues/{number}"
    closed = {"number": number, "title": "Retry store", "html_url": url, "state": "closed"}
    lookup = Mock(return_value=Mock(returncode=0, stdout=json.dumps(closed)))
    monkeypatch.setattr("wade.providers.github.run", lookup)
    # A teammate's PR that asked nothing of this developer.
    merged = pull(
        7,
        state="MERGED",
        headRefName="store",
        viewerDidAuthor=False,
        author={"login": "ana"},
        mergedAt=ago(hours=2),
        closingIssuesReferences=closes(41),
    )
    if reference == "linked":
        # A PR for another branch than the default one closes no issue at GitHub.
        # A merge before the link would belong to earlier work on this branch.
        merged = pull(7, state="MERGED", mergedAt=datetime.now(UTC).isoformat())
        github(monkeypatch, [merged], [waiting])
        read()
    issues = [waiting] if reference == "linked" else [issue, waiting]
    github(monkeypatch, [merged], issues)
    [tip] = read().tips
    assert (tip.kind, tip.title) == ("unblocked", "“Retry queue” can start")
    assert "PR #7 merged" in tip.text and tip.work

    away = read((NOW - timedelta(hours=3), datetime.now(UTC))).away
    assert away and "unblocked" in [event.kind for event in away.events]
    assert read((NOW - timedelta(days=2), NOW - timedelta(days=1))).away is None

    visits.dismiss(tip.key)
    assert not read().tips
    monkeypatch.setattr(visits, "dismissed", lambda: frozenset())
    assert read().tips

    if reference != "native":
        # Without such a merge, nobody pays for a request about each written dependency.
        lookup.reset_mock()
        github(monkeypatch, [{**merged, "mergedAt": ago(days=9)}], issues)
        assert not read().tips
        assert reference == "linked" or not any("issues/41" in str(c) for c in lookup.mock_calls)
        lookup.return_value.stdout = json.dumps({**closed, "state": "open"})
        github(monkeypatch, [merged], issues)
        assert not read().tips
        return

    # Still blocked by something else, or an old merge: nothing to say.
    waiting["blockedBy"] = {"nodes": [before, {**before, "number": 40, "state": "OPEN"}]}
    github(monkeypatch, [merged], [issue, waiting])
    assert not read().tips
    waiting["blockedBy"] = {"nodes": [before]}
    github(monkeypatch, [{**merged, "mergedAt": ago(days=9)}], [issue, waiting])
    assert not read().tips


def test_two_open_prs_that_change_the_same_files(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    mine = pull(8, headRefName="mine", files=changed("src/api.py", "src/retry.py", "uv.lock"))
    theirs = pull(
        9,
        headRefName="theirs",
        viewerDidAuthor=False,
        author={"login": "ana"},
        files=changed("src/api.py", "src/retry.py", "uv.lock"),
    )
    github(monkeypatch, [theirs, mine])
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        shown = tab.post("/api/today").raise_for_status()
        [tip] = shown.json()["brief"]["tips"]
        assert tip["title"] == "PR #8 and PR #9 overlap" and tip["label"] == "Open PR #8"
        assert "api.py and 1 more for feature/payments" in tip["text"]
        # The list of files is only a means. Neither the page nor the saved copy gets it.
        assert "src/retry.py" not in shown.text and "src/retry.py" not in files()

        # The answer already leaves out the dismissed tip, and so does the next `wade ui`.
        left = tab.post("/api/brief", json={"dismiss": tip["key"]}).raise_for_status().json()
        assert left["tips"] == []
        assert not read().tips
        assert tab.post("/api/brief", json={"dismiss": "../x"}).status_code == 400
    monkeypatch.setattr(visits, "dismissed", lambda: frozenset())
    assert read().tips

    def alone(**change: Any) -> None:
        github(monkeypatch, [{**theirs, **change}, mine])
        assert not read().tips, change

    alone(baseRefName="main")
    alone(state="MERGED", mergedAt=ago(hours=1))
    alone(files=changed("uv.lock"))  # Tools write it again.
    alone(files=changed("src/api.py", more=True))  # Part of a list proves nothing.
    github(monkeypatch, [theirs, {**mine, "viewerDidAuthor": False, "author": {"login": "bo"}}])
    assert not read().tips  # Neither of them is this developer's to update.

    github(monkeypatch, [theirs, mine])
    cli("repo", "add", "--as", "client", "--exclude", "src/api.py")
    [tip] = read().tips
    assert "api.py" not in tip.text and "retry.py" in tip.text
    cli("repo", "add", "--as", "client", "--exclude", "src/**")
    assert not read().tips


def test_a_finished_checkout_is_a_tip_until_it_is_gone(
    site: GitHub, act: test_work_page.Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_work_page.test_delivery_status.register(monkeypatch)
    test_work_page.live_view(site, monkeypatch)
    deliver(site, monkeypatch)
    assert not read().tips
    site.ci = "SUCCESS"
    site.codex(site.head)
    site.host.prompt.side_effect = [True, False]
    assert "Kept the local checkout" in act("merge")
    site.host.pull["mergedAt"] = ago(minutes=1)
    [tip] = read().tips
    assert tip.kind == "cleanup" and tip.label == "Clean up" and tip.work
    away = read((NOW - timedelta(hours=1), datetime.now(UTC))).away
    assert away and away.events[0].kind == "merged"
    site.host.prompt.side_effect = None
    assert "Removed the clean" in act("cleanup")
    assert not read().tips


@pytest.mark.skipif(not api.pty_supported(), reason="Jobs need a POSIX terminal")
def test_an_open_tool_that_stopped_writing(
    start: Callable[..., Job], host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = start("stubborn")
    until(lambda: jobs.load(job.common, job.id).terminal)
    assert not job_views.recent("client").jobs[0].quiet  # Seconds of silence are normal.
    monkeypatch.setattr(job_views, "_QUIET", timedelta())
    view = until(lambda: (v := job_views.recent("client").jobs[0]).quiet and v)
    assert view.quiet <= datetime.now(UTC)
    [tip] = briefing.tips((), (view,), frozenset(), NOW)
    assert (tip.kind, tip.job, tip.at) == ("quiet", job.id, view.quiet)
    # Once it writes again, a later silence is another one.
    later = view.model_copy(update={"quiet": view.quiet + timedelta(hours=1)})
    assert briefing.tips((), (later,), frozenset({tip.key}), NOW)
    assert not briefing.tips((), (view,), frozenset({tip.key}), NOW)


def test_what_happened_during_an_absence(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")

    def said(login: str, state: str, **time: float) -> dict[str, Any]:
        author = {"__typename": "User", "login": login}
        return {
            **{"state": state, "submittedAt": ago(**time), "author": author, "body": "PRIVATE"},
            **{"commit": {"oid": git("rev-parse", "HEAD")}, "url": "x"},
            "viewerDidAuthor": login == "dev",
        }

    answers = [
        said("ana", "COMMENTED", hours=3),
        said("ana", "CHANGES_REQUESTED", hours=2),
        said("bo", "APPROVED", hours=1),
        said("dev", "COMMENTED", hours=1),
    ]
    me = {"login": "dev"}
    rows = [
        pull(1, title="Answered", headRefName="a", author=me, reviews={"nodes": answers}),
        pull(2, title="Early", headRefName="b", author=me, reviews={"nodes": answers[:1]}),
        pull(3, title="Merged", headRefName="c", state="MERGED", mergedAt=ago(minutes=90)),
        pull(4, title="Dropped", headRefName="d", state="CLOSED", closedAt=ago(minutes=80)),
        pull(5, title="Just now", headRefName="e", state="MERGED", mergedAt=ago(minutes=5)),
        pull(6, title="New", headRefName="f", viewerDidAuthor=False, createdAt=ago(minutes=70)),
    ]
    rows[-1]["author"] = {"login": "ana"}
    rows[-1]["reviewRequests"] = {"nodes": [{"requestedReviewer": me}]}
    github(monkeypatch, rows)
    away = read((NOW - timedelta(hours=2.5), NOW - timedelta(minutes=30))).away
    assert away and [(event.title, event.kind, event.text) for event in away.events] == [
        ("New", "opened", "ana opened PR #6 and asks for your review"),
        ("Dropped", "closed", "PR #4 closed without a merge"),
        ("Merged", "merged", "PR #3 merged into feature/payments"),
        # One line for each PR, with the answer that matters most.
        ("Answered", "changes", "ana asked for changes on PR #1"),
    ]
    assert "PRIVATE" not in away.model_dump_json()


def test_only_a_real_absence_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    one, every = visits.Log("client"), visits.Log(None)
    assert one.absence(NOW) is None  # The first visit has nothing to look back on.
    one.look(NOW)
    every.look(NOW)
    coffee = NOW + timedelta(minutes=10)
    one.look(coffee)
    assert one.absence(coffee) is None

    lunch = coffee + timedelta(hours=1)
    assert one.absence(lunch) == (coffee, lunch)  # Before the page reported anything.
    one.look(lunch)
    # It stays while someone works on, reloads the page or starts WADE again.
    later = lunch + timedelta(minutes=20)
    one.look(later)
    assert visits.Log("client").absence(later) == (coffee, lunch)
    one.read(later)
    assert one.absence(later) is None
    # A page for one repository says nothing about the others.
    assert every.absence(later) == (NOW, later)

    visits.dismiss("a" * 16)
    assert one.absence(later) is None and visits.dismissed() == {"a" * 16}
    (tmp_path / ".wade" / "personal" / "visits.json").write_text("{")
    assert one.absence(later) is None and not visits.dismissed()
    one.look(later + timedelta(minutes=5))
    assert one.absence(later + timedelta(hours=1))
