"""Tips and the summary of an absence. They come from checked facts and stay on this computer."""

from __future__ import annotations

import json
import re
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
from wade.models.brief import Brief, Happened, Visit
from wade.models.daily import Part, ProjectFacts
from wade.models.job import Job
from wade.services import briefing, cockpit, daily, job_views, jobs, personal, visits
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
        view.cards,
        running,
        hidden=visits.dismissed(),
        absence=Visit(looked=away[1], left=away[0], back=away[1]) if away else None,
        now=datetime.now(UTC),
    )


def lookups(
    monkeypatch: pytest.MonkeyPatch,
    prs: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    states: dict[int, str],
) -> Mock:
    """GitHub answers the daily reading, and then the state of single issues."""
    page = github(monkeypatch, prs, issues).return_value

    def answer(command: list[str], **_: Any) -> Any:
        asked = {int(n) for n in re.findall(r"issue\(number:(\d+)\)", " ".join(command))}
        if not asked:
            return page
        rows = {f"i{n}": {"number": n, "state": states[n]} if n in states else None for n in asked}
        data = {"data": {"repository": {"nameWithOwner": "Acme/Client", **rows}}}
        # gh fails for one unknown number and still prints the others.
        return Mock(returncode=int(None in rows.values()), stdout=json.dumps(data))

    run = Mock(side_effect=answer)
    monkeypatch.setattr("wade.providers.daily.run", run)
    return run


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
        # The linked task itself has left the list of open ones.
        url = f"{test_daily.ORIGIN}/issues/42"
        row = {"number": 42, "title": "Fix payment", "html_url": url, "state": "closed"}
        one = Mock(return_value=Mock(returncode=0, stdout=json.dumps(row)))
        monkeypatch.setattr("wade.providers.github.run", one)
    issues = [waiting] if reference == "linked" else [issue, waiting]
    lookups(monkeypatch, [merged], issues, {number: "CLOSED"})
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
        lookups(monkeypatch, [merged], issues, {number: "OPEN"})
        assert not read().tips
        # Without such a merge, nobody pays for a request about each written dependency.
        old = {**merged, "mergedAt": ago(days=9)}
        lookup = lookups(monkeypatch, [old], issues, {number: "CLOSED"})
        assert not read().tips and lookup.call_count == 1
        return

    # Still blocked by something else, or an old merge: nothing to say.
    waiting["blockedBy"] = {"nodes": [before, {**before, "number": 40, "state": "OPEN"}]}
    github(monkeypatch, [merged], [issue, waiting])
    assert not read().tips
    waiting["blockedBy"] = {"nodes": [before]}
    github(monkeypatch, [{**merged, "mergedAt": ago(days=9)}], [issue, waiting])
    assert not read().tips


def test_one_merge_can_free_many_tasks(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    issue = link_github_issue(monkeypatch)
    merged = pull(
        7,
        state="MERGED",
        headRefName="store",
        mergedAt=ago(hours=2),
        closingIssuesReferences=closes(41),
    )
    waiting = [
        {**issue, "number": number, "title": f"Task {number}", "body": "**Depends on:** #41"}
        for number in range(50, 56)
    ]
    waiting[-1]["body"] = "**Depends on:** #41, #40"  # Which is still open.
    waiting[-2]["body"] = "**Depends on:** #41, #9000"  # Which nobody can read.
    lookup = lookups(monkeypatch, [merged], waiting, {41: "CLOSED", 40: "OPEN"})
    found = [tip.title for tip in read().tips]
    assert sorted(found) == [f"“Task {number}” can start" for number in range(50, 54)]
    assert lookup.call_count == 2  # The daily reading, and one more for all of them.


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


def test_an_overlap_names_no_pr_that_a_clone_leaves_out(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    pulls = [pull(n, headRefName=f"topic-{n}", files=changed("src/api.py")) for n in (8, 9)]
    github(monkeypatch, pulls)
    view = cockpit.overview(None, offline=False, quota=None)

    def tips(**seen: tuple[int, ...]) -> list[tuple[tuple[str, ...] | None, tuple[str, ...]]]:
        """Another clone of this repository, with other exclusions for its branches."""
        cards = []
        for card in view.cards:
            if not card.work.pulls:
                continue  # The checkout itself.
            [found] = card.work.pulls
            parts = {
                name: Part(holds=True, pulls=(found.url,) if found.key.number in numbers else ())
                for name, numbers in seen.items()
            }
            here = card.work.registrations["client"]
            more = {"also": ("twin",), "parts": parts, "registrations": dict.fromkeys(seen, here)}
            cards.append(card.model_copy(update={"work": card.work.model_copy(update=more)}))
        return [(t.projects, t.also) for t in briefing.tips(cards, (), frozenset(), NOW)]

    # A view needs one repository with each PR.
    every = ("client", "twin")
    assert tips(client=(8, 9), twin=(8, 9)) == [(every, every)]
    [(sees, also)] = tips(client=(8, 9), twin=(9,))
    assert {sees, also} == {("client",), every}
    [(sees, also)] = tips(client=(8,), twin=(9,))
    assert {sees, also} == {("client",), ("twin",)}


@pytest.mark.parametrize("same_merge", [False, True])
def test_only_the_repository_that_observed_a_pr_merge_can_name_it_in_a_tip(
    project: Path, monkeypatch: pytest.MonkeyPatch, same_merge: bool
) -> None:
    issue = link_github_issue(monkeypatch)
    cli("repo", "add", "--as", "client")
    twin = project.parent / "twin"
    git("clone", "-q", str(project), str(twin))
    git("-C", str(twin), "remote", "set-url", "origin", test_daily.ORIGIN)
    cli("repo", "add", str(twin), "--as", "twin")
    waiting = {**issue, "number": 43, "title": "Retry queue", "body": "**Depends on:** #41"}
    merged = pull(7, state="MERGED", mergedAt=ago(hours=2), closingIssuesReferences=closes(41))
    lookups(monkeypatch, [merged], [issue, waiting], {41: "CLOSED"})
    original = daily._providers

    def providers(facts: ProjectFacts, *args: Any, **kwargs: Any) -> ProjectFacts:
        found = original(facts, *args, **kwargs)
        if facts.project.alias == "twin":
            [key] = found.pulls
            update = {"title": "Renamed"} if same_merge else {"state": "ready", "merged_at": None}
            found.pulls[key] = found.pulls[key].model_copy(update=update)
        return found

    monkeypatch.setattr(daily, "_providers", providers)
    view = daily.collect()
    [work] = [item for item in view.work if item.task and item.task.key.task_id == "43"]
    assert work.cleared_by(("client",)) == "PR #7 merged"
    assert work.cleared_by(("twin",)) == ("PR #7 merged" if same_merge else None)


def test_dismissal_follows_the_visible_overlap_and_branch(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client", "--exclude", "private/**")
    mine = pull(8, headRefName="mine")
    theirs = pull(9, headRefName="theirs", viewerDidAuthor=False, author={"login": "ana"})

    def shared(*paths: str, base: str = "main") -> None:
        common = {"baseRefName": base, "files": changed(*paths)}
        github(monkeypatch, [{**mine, **common}, {**theirs, **common}])

    shared("docs/guide.md", "src/api.py")
    [first] = read().tips
    visits.dismiss(first.key)
    shared("src/api.py", "docs/guide.md", "uv.lock", "private/file")
    assert not read().tips
    # Same first file and count. A different shared path is still a new conflict.
    shared("docs/guide.md", "src/payments.py")
    [changed_files] = read().tips
    visits.dismiss(changed_files.key)
    shared("docs/guide.md", "src/payments.py", base="release")
    [retargeted] = read().tips
    assert "release" in retargeted.text
    assert "src/payments.py" not in files()


def test_overlap_reads_exclusions_only_for_shared_files_and_once_per_project(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    pulls = [pull(n, headRefName=f"topic-{n}", files=changed(f"{n}.py")) for n in range(1, 7)]
    github(monkeypatch, pulls)
    view = cockpit.overview(None, offline=False, quota=None)
    rules = Mock(wraps=personal.exclusions)
    with monkeypatch.context() as patch:
        patch.setattr(personal, "exclusions", rules)
        assert not briefing.tips(view.cards, (), frozenset(), NOW)
        rules.assert_not_called()

    github(monkeypatch, [{**p, "files": changed("shared.py")} for p in pulls])
    view = cockpit.overview(None, offline=False, quota=None)
    monkeypatch.setattr(personal, "exclusions", rules)
    assert briefing.tips(view.cards, (), frozenset(), NOW)
    rules.assert_called_once()
    # A second calculation must check the rules again, even for the same view.
    rules.side_effect = personal.PersonalError("unreadable")
    assert not briefing.tips(view.cards, (), frozenset(), NOW)
    assert rules.call_count == 2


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


def test_a_project_visit_does_not_overwrite_the_previous_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / ".wade" / "personal" / "visits.json"
    path.parent.mkdir(parents=True)
    previous = json.dumps({"pages": {}, "dismissed": ["a" * 16]})
    path.write_text(previous)
    assert visits.dismissed() == {"a" * 16}
    visits.dismiss("b" * 16)
    assert visits.dismissed() == {"a" * 16, "b" * 16}
    assert path.read_text() == previous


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
    assert one.absence(lunch) == Visit(looked=lunch, left=coffee, back=lunch)
    one.look(lunch)
    # It stays while someone works on, reloads the page or starts WADE again.
    later = lunch + timedelta(minutes=20)
    one.look(later)
    assert visits.Log("client").absence(later) == Visit(looked=later, left=coffee, back=lunch)
    one.read(later, coffee, None)
    assert one.absence(later) is None
    # A page for one repository says nothing about the others.
    assert every.absence(later) == Visit(looked=later, left=NOW, back=later)
    every.read(later, NOW, ["client"])
    assert every.absence(later) == Visit(
        looked=later, left=NOW, back=later, read_projects=(("client",),)
    )
    # Each view counts apart, because a conversation about both of them showed in neither one.
    every.read(later, NOW, ["client"], marks=["old-client"])
    every.read(later, NOW, ["other"], marks=["other"])
    talk = {"kind": "finished", "at": later, "title": "Asked", "text": "", "job": "j"}

    def read(*about: str, **more: object) -> bool:
        visit = visits._load().pages[""]
        projects = about or None
        marks = {name: "old-client" if name == "client" else name for name in about}
        event = Happened.model_validate(talk | {"projects": projects, "marks": marks} | more)
        return briefing._read(event, visit)

    assert read("client") and read("client", "other", job=None)
    assert not read("client", marks={"client": "replacement"})
    assert not read("client", job=None, marks={"client": "replacement"})
    assert not read("client", "other") and not read()
    every.read(later, NOW, ["client", "other"], marks=["old-client", "other"])
    assert read("client", "other") and not read()
    assert visits._load().pages[""].read_projects == (("client", "other"),)
    earlier = {"looked": later, "read_projects": ["client", "other"]}  # An earlier WADE wrote it.
    assert Visit.model_validate_json(json.dumps(earlier, default=str)).read_projects == (
        ("client",),
        ("other",),
    )
    # A later break, even in the same repository, starts a new summary.
    evening = later + timedelta(hours=2)
    every.look(evening)
    every.read(evening, NOW, None)
    assert every.absence(evening) == Visit(looked=evening, left=later, back=evening)

    visits.dismiss("a" * 16)
    assert one.absence(later) is None and visits.dismissed() == {"a" * 16}
    (tmp_path / ".wade" / "personal" / "project-visits.json").write_text("{")
    assert one.absence(later) is None and not visits.dismissed()
    one.look(later + timedelta(minutes=5))
    assert one.absence(later + timedelta(hours=1))
    # A full disk costs this summary. It must not cost the page its running actions.
    monkeypatch.setattr(visits, "file_lock", Mock(side_effect=OSError))
    one.look(later + timedelta(hours=1))
