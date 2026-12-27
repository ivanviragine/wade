"""The WADE check. Only the assistant is a stand-in, so its advice always meets real facts."""

from __future__ import annotations

import json
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.ai_tools import AbstractAITool, account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, UsageStatus

from tests.integration import test_daily
from tests.integration.test_briefing import ago, changed
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, files, git, github, link_github_issue, pull
from tests.integration.test_usage_alerts import account, window
from wade.models.activity import Exclusions
from wade.models.cockpit import Card, Share
from wade.models.daily import Part
from wade.models.heads_up import CheckChange, CheckChoice
from wade.models.reading import FailedCheck, FailedChecks
from wade.services import ask, briefing, cockpit, heads_up, personal, repo_groups, visits
from wade.services.cockpit_server import CockpitServer
from wade.utils import desktop
from wade.utils.desktop import idle  # The real one.

project = test_daily.project
TAB = "a" * 32
SAID = {
    "subject": 0,
    "title": "Fix the red PR first",
    "text": "The retry task probably waits for it.",
    "notify": True,
    "fix": None,
}
FIX = {"cause": "test_retry fails.", "instruction": "Reset the count.\nKeep the test."}


def answer(note: dict[str, Any] | None) -> api.AskResult:
    return api.AskResult(
        status=api.AskStatus.SUCCEEDED,
        duration_seconds=1,
        delivery="prompt",
        provenance=api.CliProvenance(tool=AIToolID.CLAUDE),
        output=api.JsonOutput(value={"heads_up": note}),
    )


def broken(number: int = 20, **more: object) -> dict[str, Any]:
    """A PR of this developer whose CI failed."""
    head = f"{number:040d}"
    red = {"nodes": [{"commit": {"oid": head, "statusCheckRollup": {"state": "FAILURE"}}}]}
    fields = {"title": "Keep one retry", "headRefName": f"b{number}", "headRefOid": head}
    return pull(number, **{**fields, "commits": red, "changes": {"nodes": []}, **more})


@pytest.fixture
def asked(project: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    issue = link_github_issue(monkeypatch)
    cli("repo", "add", "--as", "client", "--exclude-task", "44")
    waiting = {**issue, "number": 43, "title": "Retry queue", "body": "SECRET BODY"}
    hidden = {**issue, "number": 44, "title": "Confidential"}
    github(monkeypatch, [broken()], [waiting, hidden])
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    model = Mock(return_value=answer(SAID), issue=issue)
    monkeypatch.setattr(api, "ask", model)
    monkeypatch.setattr(api, "record_usage_attempt", Mock())
    free = [(AIToolID.CLAUDE, account(window(10)))]
    monkeypatch.setattr(account_usage, "read_account_usage", lambda _: free)
    return model


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Mock:
    notify = Mock(return_value=True)
    monkeypatch.setattr(desktop, "notify", notify)
    return notify


def server() -> CockpitServer:
    ui = CockpitServer(None, offline=False, quota=None)
    ui.attended = True
    return ui


def failing(monkeypatch: pytest.MonkeyPatch, *checks: FailedCheck, head: str = "") -> Mock:
    """What GitHub says about the failed checks of a PR in the view."""

    def read(_: object, wanted: Any) -> FailedChecks:
        found = checks or (FailedCheck(name="tests", result="failed", log="E assert 2 == 1"),)
        return FailedChecks(head=head or f"{wanted.number:040d}", checks=found)

    reads = Mock(side_effect=read)
    monkeypatch.setattr(cockpit, "failed_checks", reads)
    return reads


def choose(every: int | None = 60, **choice: object) -> None:
    heads_up._choose(CheckChange.model_validate({"every": every, **choice}))


def sent_to(model: Mock) -> dict[str, Any]:
    prompt = model.call_args.args[0].prompt
    found: dict[str, Any] = json.loads(prompt[prompt.index('{"now"') :])
    return found


def test_a_check_points_at_one_verified_piece_of_work(asked: Mock, sent: Mock) -> None:
    with server() as ui, browser(ui) as tab:
        wish = "Tell me about old PRs"
        choice = {"every": 60, "topics": ["ci", "tasks"], "wish": wish, "logs": False}
        panel = tab.post("/api/check", json={"action": "save", "change": choice}).json()
        assert panel["choice"] == choice and panel["assistant"] == "claude"
        assert asked.call_count == 0
        panel = tab.post("/api/check", json={"action": "run"}).raise_for_status().json()
        assert panel["status"]["note"] == "" and panel["status"]["at"]

        request = asked.call_args.args[0]
        assert request.require_blocked == {
            api.RestrictionChannel.FILE_EDITS,
            api.RestrictionChannel.SHELL_WRITES,
        }
        for private in ("SECRET BODY", "Confidential", str(Path.cwd())):
            assert private not in request.prompt
        data = sent_to(asked)
        assert data["wish"] == wish
        rows = {row["title"]: row["facts"] for row in data["subjects"]}
        assert rows == {
            "Fix payment": ["Ready to start"],
            "Keep one retry": ["CI failed on PR #20"],
            "Retry queue": ["Ready to start"],
        }

        view = tab.post("/api/today", json={"saved": True}).json()
        [item] = view["brief"]["heads_up"]
        assert (item["title"], item["about"]) == (SAID["title"], "Keep one retry")
        assert item["by"] == "claude"
        assert item["facts"] == ["CI failed on PR #20"] and item["label"] == "Open PR #20"
        assert item["work"] in [card["key"] for card in view["cards"]]
        # Nobody has this page open, so it also reaches the desktop, led by WADE's own fact.
        sent.assert_called_once()
        assert sent.call_args.args[0] == "WADE · CI failed on PR #20"
        for text in (SAID["title"], SAID["text"]):
            assert text not in files()

        # It says nothing twice, and the assistant learns what the developer already heard.
        again = tab.post("/api/check", json={"action": "run"}).json()
        assert [row["told"] for row in sent_to(asked)["subjects"]] == [True, False, False]
        assert again["status"]["note"] == "Nothing needs you." and sent.call_count == 1
        tab.post("/api/brief", json={"dismiss": item["key"]})
        assert not tab.post("/api/brief", json={}).json()["heads_up"]


def test_other_facts_end_a_heads_up_and_deserve_a_new_one(
    asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    choose(topics=("ci", "merge"))
    with server() as ui:
        ui.check.run(asked=True)
        [first] = ui.refresh().brief.heads_up
        github(monkeypatch, [broken(mergeStateStatus="DIRTY")])
        assert not ui.refresh().brief.heads_up
        ui.check.run(asked=True)
        [second] = ui.refresh().brief.heads_up
        assert second.facts == ("CI failed on PR #20", "PR #20 conflicts with feature/payments")
        assert second.key != first.key
        choose(topics=("reviews",))
        assert not ui.refresh().brief.heads_up  # They no longer want to hear about CI.
        # Nothing under this choice, so nobody pays for a call.
        ui.check.run(asked=True)
        assert ui.check.status().note == "Nothing to look at." and asked.call_count == 2


@pytest.mark.parametrize(
    "note",
    [
        None,
        {**SAID, "subject": 7},
        {**SAID, "subject": -1},
        {**SAID, "title": " "},
        {**SAID, "title": "Two\nlines"},
        {**SAID, "text": "x" * 700},
        {**SAID, "text": "\x1b[31mred"},
    ],
)
def test_silence_and_anything_unverifiable_show_nothing(
    asked: Mock, sent: Mock, note: dict[str, Any] | None
) -> None:
    asked.return_value = answer(note)
    with server() as ui:
        ui.check.run(asked=True)
        assert ui.check.status().note == "Nothing needs you."
        assert not ui.refresh().brief.heads_up
    sent.assert_not_called()


@pytest.mark.parametrize("change", ["exclusion", "facts", "choice", "title", "size", "timeout"])
def test_a_change_during_the_call_drops_the_answer(
    asked: Mock, sent: Mock, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    choose()
    same = {"createdAt": ago(days=1), "additions": 1, "deletions": 0}
    github(monkeypatch, [broken(**same)])
    with server() as ui:

        def slow(*_: object, **__: object) -> api.AskResult:
            # The page is hidden, so nobody else reads GitHub meanwhile.
            if change == "exclusion":
                cli("repo", "add", "--as", "client", "--exclude-task", "43")
            elif change == "facts":
                github(monkeypatch, [pull(20, state="MERGED", mergedAt=ago(hours=0))])
            elif change == "timeout":  # Then only the saved copy still says the same.
                github(monkeypatch, []).side_effect = TimeoutError
            elif change in ("title", "size"):
                other = {"title": "Rename it"} if change == "title" else {"additions": 900}
                github(monkeypatch, [broken(**{**same, **other})])
            else:
                choose(topics=("tasks",))
            return answer(SAID)

        asked.side_effect = slow
        ui.check.run(asked=False)
        assert ui.check.status().note == "Your work changed during the check."
        assert not ui.brief(ui.view or ui.refresh()).heads_up
    sent.assert_not_called()


def test_saved_facts_are_not_worth_a_call(asked: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    with server() as ui:
        assert ui.refresh().cards
        github(monkeypatch, []).side_effect = TimeoutError
        ui.check.run(asked=True)
        assert ui.check.status().note == "GitHub or your tracker did not answer."
        assert asked.call_count == 0 and ui.refresh().cards


def test_turning_it_off_also_ends_the_running_check(asked: Mock, sent: Mock) -> None:
    choose()

    def slow(*_: object, **__: object) -> api.AskResult:
        choose(None)
        return answer(SAID)

    asked.side_effect = slow
    with server() as ui:
        ui.check.run(asked=False)
        assert asked.call_count == 1 and not ui.refresh().brief.heads_up
        sent.assert_not_called()
        ui.check.run(asked=True)  # Their own click still gets its answer.
        assert ui.refresh().brief.heads_up


def test_a_schedule_runs_once_for_every_page_and_a_failure_counts(asked: Mock) -> None:
    asked.return_value = api.AskResult(
        status=api.AskStatus.FAILED,
        duration_seconds=1,
        delivery="prompt",
        provenance=api.CliProvenance(tool=AIToolID.CLAUDE),
    )
    with server() as one, server() as two:
        one.check._scheduled()
        assert asked.call_count == 0  # Off until someone chooses.
        choose(15)
        one.check._scheduled()
        assert "could not answer" in one.check.status().note
        two.check._scheduled()
        one.check._scheduled()
        assert asked.call_count == 1

        def started(**before: float) -> None:
            with heads_up._locked() as record:
                at = datetime.now(UTC) - timedelta(**before)
                heads_up._save(record.model_copy(update={"started": at}))

        started(minutes=14)
        two.check._scheduled()
        assert asked.call_count == 1
        asked.return_value = answer(None)
        started(minutes=16)
        two.check._scheduled()
        started(days=-1)  # The clock went back.
        one.check._scheduled()
        assert asked.call_count == 3
        with one.check._running, pytest.raises(heads_up.ConfigError, match="already running"):
            one.check.run(asked=True)


def test_it_waits_for_the_developer_and_for_quota(
    asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    choose()
    used = {"percent": 85.0, "status": UsageStatus.AVAILABLE}
    monkeypatch.setattr(
        account_usage,
        "read_account_usage",
        lambda _: [(AIToolID.CLAUDE, account(window(used["percent"]), status=used["status"]))],
    )
    with server() as ui:
        ui.check._scheduled()
        assert ui.check.status().note == "Paused. Claude Code has used 85% of a limit."
        used["percent"] = 20.0
        monkeypatch.setattr(ui.limits, "_readings", None)
        ui.actions._seen = time.monotonic() - 7200
        monkeypatch.setattr(desktop, "idle", lambda: None)  # Such a computer cannot tell.
        ui.check._scheduled()
        assert ui.check.status().note == "Waiting until you are back."
        monkeypatch.setattr(desktop, "idle", lambda: timedelta(hours=9))
        ui.check._scheduled()
        assert asked.call_count == 0
        # They work in an editor, so nobody saw the page for two hours.
        monkeypatch.setattr(desktop, "idle", lambda: timedelta(minutes=3))
        ui.check._scheduled()
        assert asked.call_count == 1


@pytest.mark.parametrize("model", [None, "claude-opus-5-6", "claude-sonnet-5-6"])
def test_every_limit_of_the_account_counts(
    asked: Mock, monkeypatch: pytest.MonkeyPatch, model: str | None
) -> None:
    usage = account(
        window(10, name="Current week (all models)", pool_id="all"),
        window(95, name="Current week (Opus)", pool_id="opus"),
    )
    monkeypatch.setattr(account_usage, "read_account_usage", lambda _: [(AIToolID.CLAUDE, usage)])
    with server() as ui:
        said = ui.check._full(ask.AskChoice(tool=AIToolID.CLAUDE, model=model))
    assert said == "Paused. Claude Code has used 95% of a limit."


@pytest.mark.parametrize(
    "usage,waits",
    [
        (account(window(10)), False),
        (account(window(10), status=UsageStatus.PARTIAL), True),
        (account(window(10), window(None)), True),
        (account(window(10), window(None, unlimited=True)), False),
        (account(status=UsageStatus.TIMED_OUT), True),
        (account(status=UsageStatus.UNAVAILABLE), True),
        (account(status=UsageStatus.UNSUPPORTED), False),
        (account(status=UsageStatus.NOT_SIGNED_IN), False),
        (None, True),
    ],
)
def test_an_unknown_reading_is_not_free_capacity(
    asked: Mock, monkeypatch: pytest.MonkeyPatch, usage: AccountUsage | None, waits: bool
) -> None:
    found = [(AIToolID.CLAUDE, usage)] if usage else []
    monkeypatch.setattr(account_usage, "read_account_usage", lambda _: found)
    choose()
    with server() as ui:
        ui.check._scheduled()
        assert asked.call_count == (0 if waits else 1)
        assert ("cannot read the limits of Claude Code" in ui.check.status().note) == waits
        ui.check.run(asked=True)  # The developer's own click decides for itself.
        assert asked.call_count == (1 if waits else 2)


def test_work_beyond_the_limit_gets_its_turn(
    asked: Mock, sent: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    choose(topics=("ci",))
    monkeypatch.setattr(heads_up, "_MOST", 2)
    github(monkeypatch, [broken(n, title=f"Change {n}") for n in (20, 21, 22, 23)])
    heard = []
    with server() as ui:
        for _ in range(4):
            told = Mock(side_effect=lambda *_, **__: answer({**SAID, "subject": pick()}))
            monkeypatch.setattr(api, "ask", told)

            def pick(model: Mock = told) -> int:
                rows = sent_to(model)["subjects"]
                assert len(rows) == 2 and sent_to(model)["omitted"] == 2
                [first, *_] = [row for row in rows if not row["told"]]
                heard.append(first["title"])
                return int(first["number"])

            ui.check.run(asked=True)
        ui.check.run(asked=True)
        assert ui.check.status().note == "Nothing new."
    assert sorted(heard) == [f"Change {n}" for n in (20, 21, 22, 23)]


def test_only_someone_elsewhere_gets_a_notification(asked: Mock, sent: Mock) -> None:
    with server() as ui, browser(ui) as tab:
        tab.post("/api/jobs", json={"viewer": TAB, "watching": True}).raise_for_status()
        ui.check.run(asked=True)
        assert len(ui.refresh().brief.heads_up) == 1
        tab.post("/api/jobs", json={"viewer": TAB, "watching": False})
        asked.return_value = answer({**SAID, "subject": 1, "notify": False})
        ui.check.run(asked=True)
        assert len(ui.refresh().brief.heads_up) == 2
    sent.assert_not_called()


def test_only_an_attended_page_online_can_run_it(asked: Mock) -> None:
    for offline, attended in ((True, True), (False, False)):
        with CockpitServer(None, offline=offline, quota=None) as ui, browser(ui) as tab:
            ui.attended = attended
            assert tab.post("/api/check", json={"action": "read"}).status_code == 200
            refused = tab.post("/api/check", json={"action": "run"})
            assert refused.status_code == 400 and "online" in refused.json()["message"]
            assert tab.post("/api/today").json()["brief"]["check"] is None
    with server() as ui, browser(ui) as tab:
        for choice in ({"every": 1}, {"topics": []}, {"topics": ["code"]}, {"wish": "x" * 301}):
            body = {"action": "save", "change": choice}
            assert tab.post("/api/check", json=body).status_code == 400
    assert asked.call_count == 0


def test_it_uses_the_chosen_assistant_or_none(asked: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    def saved(tool: str) -> Mock:
        choice = ask.AskChoice(tool=AIToolID(tool))
        return Mock(default=choice, tools={AIToolID.CLAUDE: Mock()})

    for tool, problem in (
        ("antigravity-cli", "cannot run this"),
        ("codex", "is not installed"),
    ):
        monkeypatch.setattr(ask, "settings", lambda tool=tool: saved(tool))
        with server() as ui, browser(ui) as tab:
            assert problem in tab.post("/api/check", json={"action": "read"}).json()["problem"]
            body = {"action": "save", "change": {"every": 60}}
            assert problem in tab.post("/api/check", json=body).json()["message"]
            with pytest.raises(heads_up.ConfigError, match=problem):
                ui.check.run(asked=True)
    assert asked.call_count == 0


def test_two_tabs_keep_each_others_choices(asked: Mock) -> None:
    with server() as ui, browser(ui) as tab:

        def save(**change: object) -> dict[str, Any]:
            body = {"action": "save", "change": change}
            found: dict[str, Any] = tab.post("/api/check", json=body).raise_for_status().json()
            return found["choice"]

        save(every=30, topics=["ci"])
        save(wish="Old PRs")
        save(logs=True)
        kept = {"topics": ["merge"], "wish": "Old PRs", "logs": True}
        assert save(topics=["merge"]) == {**kept, "every": 30}
        assert save(every=None) == {**kept, "every": None}


def test_a_tip_never_takes_a_file_name_to_the_assistant(
    asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    both = changed("payroll.csv")
    github(monkeypatch, [broken(20, files=both), broken(21, files=both)])
    with server() as ui:
        assert "payroll.csv" in ui.refresh().brief.tips[0].text
        ui.check.run(asked=True)
    assert sent_to(asked)["tips"] == ["PR #20 and PR #21 overlap"]
    assert "payroll" not in asked.call_args.args[0].prompt


def test_every_topic_names_what_the_page_shows(
    asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ana = {"__typename": "User", "login": "ana"}
    said = {"state": "APPROVED", "submittedAt": ago(hours=2), "author": ana, "url": "x"}
    approved = broken(21, title="Approved", mergeStateStatus="BEHIND")
    said |= {"commit": {"oid": approved["headRefOid"]}, "viewerDidAuthor": False, "body": ""}
    approved["reviews"] = {"nodes": [said]}
    theirs = broken(22, title="Theirs", viewerDidAuthor=False, author={"login": "ana"})
    theirs["reviewRequests"] = {"nodes": [{"requestedReviewer": {"login": "dev"}}]}
    open_thread = {"nodes": [{"isResolved": False, "isOutdated": False}]}
    threads = broken(23, title="Threads", reviewThreads=open_thread)
    urgent = {**asked.issue, "number": 45, "title": "Urgent one"}
    github(monkeypatch, [approved, theirs, threads], [urgent])
    with server() as ui:
        view = ui.refresh()
        found = heads_up.subjects(view.cards, [], CheckChoice(), datetime.now(UTC))
    facts = {item.title: item.facts for item in found}
    assert facts["Approved"] == (
        "CI failed on PR #21",
        "ana approved it on PR #21",
        "PR #21 is behind feature/payments",
    )
    assert facts["Threads"] == ("CI failed on PR #23", "1 open thread on PR #23")
    assert facts["Theirs"] == ("ana asks for your review of PR #22",)
    assert facts["Urgent one"] == ("Ready to start",)
    [due] = [card for card in view.cards if card.work.task and "Urgent" in card.subject]
    assert due.work.task
    soon = due.work.task.model_copy(update={"due": date(2026, 12, 26), "priority": 1})
    dated = due.model_copy(update={"work": due.work.model_copy(update={"task": soon})})
    [item] = heads_up.subjects([dated], [], CheckChoice(topics=("tasks",)), datetime.now(UTC))
    assert item.facts == ("Ready to start", "Due 2026-12-26", "Urgent")
    # Two repositories claim one PR for different tasks, so this one may have a PR already.
    unsure = due.model_copy(update={"work": due.work.model_copy(update={"uncertain": True})})
    assert not heads_up.subjects([unsure], [], CheckChoice(topics=("tasks",)), datetime.now(UTC))


def test_actions_that_wait_or_failed_count_as_agents(asked: Mock) -> None:
    now = datetime.now(UTC)

    def job(**state: object) -> Mock:
        blank = dict.fromkeys(("question", "sign_in", "ready", "quiet", "unfinished"))
        base = {"id": "1" * 32, "project": "client", "subject": "Fix", "label": "Start"}
        base |= {
            "projects": ("client",),
            "marks": {"client": "51f80ace"},
            "work": "w",
            "state": "running",
        }
        return Mock(**{**blank, **base, "live": True, "updated": now, **state})

    def facts(**state: object) -> tuple[str, ...]:
        return tuple(
            fact
            for item in heads_up.subjects([], [job(**state)], CheckChoice(topics=("agents",)), now)
            for fact in item.facts
        )

    assert facts() == ()
    assert facts(question="?") == ("WADE waits for your answer",)
    [subject] = heads_up.subjects([], [job(question="?")], CheckChoice(topics=("agents",)), now)
    assert subject.marks == {"client": "51f80ace"}
    assert facts(ready=True)[0].startswith("The AI tool is done")
    assert facts(quiet=now)[0].startswith("The AI tool has written nothing since")
    ended = {"live": False, "state": "done"}
    assert facts(**ended) == ()
    assert facts(**ended, unfinished=True) == ("Start paused before the work was done",)
    assert facts(live=False, state="failed") == ("Start failed",)
    assert facts(live=False, state="failed", updated=now - timedelta(days=2)) == ()
    assert not heads_up.subjects([], [job(question="?")], CheckChoice(topics=("ci",)), now)


def shared(card: Card) -> Card:
    """The same work, with the red PR #230 in a second repository."""
    [mine] = card.work.pulls
    url = "https://github.com/acme/other/pull/230"
    key = mine.key.model_copy(update={"repository": "github.com/acme/other", "number": 230})
    theirs = mine.model_copy(update={"key": key, "url": url})
    client, other = (Part(lists=True, holds=True, pulls=(link,)) for link in (mine.url, url))
    more = {"also": ("other",), "parts": {"client": client, "other": other}}
    work = card.work.model_copy(update={"pulls": [mine, theirs], **more})
    assert work.split() == ("client", "other") and work.seen_by(theirs) == ("other",)
    return card.model_copy(
        update={
            "work": work,
            "shares": {
                alias: Share(
                    action=None, group="you", feedback=(), subject=alias, waiting_for=(alias,)
                )
                for alias in work.split()
            },
        }
    )


def test_it_reads_failed_checks_where_the_pull_request_is(
    asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = failing(monkeypatch)
    with server() as ui:
        view = ui.refresh()
        both = shared(next(card for card in view.cards if card.work.pulls))
        both.work.pulls[0] = both.work.pulls[0].model_copy(update={"checks": "SUCCESS"})
        view = view.model_copy(update={"cards": (both,)})
        [subject] = heads_up.subjects(
            view.cards, [], CheckChoice(topics=("ci",)), datetime.now(UTC)
        )
        assert subject.together
        rules = {"client": Exclusions(), "other": Exclusions()}
        heads_up._failures(view, [subject], set(), rules)
        assert [call.args[1].project for call in reads.call_args_list] == ["other"]
        # Nothing is read for a repository whose exclusions are unknown.
        heads_up._failures(view, [subject], set(), {"client": Exclusions()})
        assert reads.call_count == 1


def test_a_damaged_file_says_so_and_keeps_today_open(asked: Mock) -> None:
    path = Path.home() / ".wade" / "personal" / "heads-up.json"
    path.write_text("{")
    with server() as ui, browser(ui) as tab:
        view = tab.post("/api/today").raise_for_status().json()
        assert "heads-up.json" in view["brief"]["check"]["note"]
        assert tab.post("/api/check", json={"action": "read"}).status_code == 400
        tab.post("/api/jobs", json={}).raise_for_status()


def test_idle_time_comes_from_the_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    run = Mock(return_value=Mock(stdout='  "HIDIdleTime" = 90000000000\n'))
    monkeypatch.setattr(desktop, "run", run)
    assert idle() == timedelta(seconds=90)
    run.return_value.stdout = ""
    assert idle() is None
    run.side_effect = OSError
    assert idle() is None
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    assert idle() is None


def test_dismissed_work_is_never_offered_again(asked: Mock) -> None:
    choose(topics=("ci",))
    with server() as ui:
        only = CheckChoice(topics=("ci",))
        [subject] = heads_up.subjects(ui.refresh().cards, [], only, datetime.now(UTC))
        visits.dismiss(briefing.digest(heads_up._mark(subject)))
        ui.check.run(asked=True)
        assert ui.check.status().note == "Nothing new." and asked.call_count == 0
    assert git("status", "--short") == ""


def test_failed_checks_go_along_only_when_wanted(
    asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = failing(monkeypatch)
    asked.return_value = answer({**SAID, "fix": FIX})
    github(monkeypatch, [broken(n) for n in (20, 21, 22)])
    choose(topics=("ci",))
    with server() as ui, browser(ui) as tab:
        ui.check.run(asked=True)
        assert "assert 2" not in asked.call_args.args[0].prompt and not reads.called
        [plain] = ui.refresh().brief.heads_up
        assert plain.advice is None  # It explained a failure that it did not see.

        choose(logs=True, topics=("ci",))
        ui.check.run(asked=True)
        rows = sent_to(asked)["subjects"]
        check = {"name": "tests", "result": "failed", "summary": "", "on_base": False}
        shown = {"checks": [{**check, "log": "E assert 2 == 1"}], "not_shown": []}
        # Two of them are enough for one call. The others keep their facts.
        assert [row.get("failed") for row in rows] == [
            {"pr": 20, **shown},
            {"pr": 21, **shown},
            None,
        ]
        [item, *_] = ui.refresh().brief.heads_up
        assert item.advice and item.advice.instruction == FIX["instruction"]
        for text in ("test_retry", "Reset the count", "assert 2"):
            assert text not in files()

        def page() -> dict[str, Any] | None:
            wanted = {"action": "checks", "project": "client", "number": 20}
            found = tab.post("/api/read", json=wanted).raise_for_status().json()
            advice: dict[str, Any] | None = found["advice"]
            return advice

        assert page() == item.advice.model_dump(mode="json")
        # Another attempt, or another commit, can fail for another reason.
        failing(monkeypatch, FailedCheck(name="tests", result="failed", url="https://x/job/2"))
        assert page() is None
        failing(monkeypatch, head="f" * 40)
        assert page() is None


def test_output_about_an_excluded_file_stays_here(
    asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "client", "--exclude", "private/**", "--exclude", "*.pem")
    where = "/home/runner/work/client/client/private/pay.py:3: in charge"
    failing(
        monkeypatch,
        FailedCheck(name="tests", result="failed", log=where),
        FailedCheck(name="deploy", result="failed", summary="Cannot read keys/live.pem"),
        FailedCheck(name="lint", result="failed", log="src/private_api.py:1 unused"),
        FailedCheck(name="tests (private/pay.py)", result="failed", log="Balance: 12345"),
        FailedCheck(name="types", result="failed", log="12345", whole="in private/pay.py\n12345"),
    )
    choose(topics=("ci",), logs=True)
    with server() as ui:
        ui.check.run(asked=True)
        [row] = sent_to(asked)["subjects"]
        assert [check["name"] for check in row["failed"]["checks"]] == ["lint"]
        unnamed = "A check about private files"
        assert row["failed"]["not_shown"] == ["tests", "deploy", unnamed, "types"]
        for secret in ("pay.py", "live.pem", "12345"):
            assert secret not in asked.call_args.args[0].prompt


@pytest.mark.parametrize(
    ("rule", "text"),
    [
        ("private docs/**", 'Error in "private docs/pay.py": internal values'),
        ("private docs/**", "https://ci/w/private%20docs/pay.py"),
        ("private docs/**", "cat private\\ docs/pay.py"),
        ("private docs/", "C:\\work\\private docs\\pay.py"),
        ("secret*.txt", "Cannot open secret plan (2).txt."),
        ("**/keys/*.pem", "/home/runner/work/app/keys/my key.pem:1"),
        ("caf\u00e9/**", 'diff "a/caf\\303\\251/pay.py"'),
        ("private/**", '{"log": "one\\nprivate/pay.py"}'),
        ("[a-c] b/", "in a b/pay.py"),
        ("**/", "anything/pay.py"),
    ],
)
def test_an_excluded_name_is_found_however_it_is_written(rule: str, text: str) -> None:
    assert personal.names_excluded(text, Exclusions(paths=("other/**", rule)))


def test_other_names_leave_the_output_readable() -> None:
    rules = Exclusions(paths=("private/**", "*.pem", ".env", "docs/*/keys.txt"))
    text = "private method, myprivate/x, src/private_api.py:1, .env.example, docs/keys.txt, x.pems"
    assert not personal.names_excluded(text, rules)
    assert not personal.names_excluded(text, Exclusions())


def test_who_ignores_ci_sends_no_output(asked: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    reads = failing(monkeypatch)
    github(monkeypatch, [broken(mergeStateStatus="DIRTY")])
    choose(topics=("merge",), logs=True)
    with server() as ui:
        ui.check.run(asked=True)
        [row] = sent_to(asked)["subjects"]
        assert row["facts"] == ["PR #20 conflicts with feature/payments"] and "failed" not in row
        assert not reads.called


def test_a_new_red_commit_deserves_a_new_look(asked: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    failing(monkeypatch, head="e" * 40)
    asked.return_value = answer({**SAID, "fix": FIX})
    choose(topics=("ci",), logs=True)
    with server() as ui:
        ui.check.run(asked=True)
        assert "failed" not in sent_to(asked)["subjects"][0]  # GitHub is ahead of this view.
        [first] = ui.refresh().brief.heads_up
        assert first.advice is None

        head = "e" * 40
        red = {"nodes": [{"commit": {"oid": head, "statusCheckRollup": {"state": "FAILURE"}}}]}
        github(monkeypatch, [broken(headRefOid=head, commits=red)])
        assert not ui.refresh().brief.heads_up
        ui.check.run(asked=True)
        [second] = ui.refresh().brief.heads_up
        assert second.advice and second.advice.head == head


@pytest.mark.parametrize("dismissed", [False, True])
def test_a_new_attempt_of_a_failed_check_deserves_a_new_look(
    dismissed: bool, asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = ago(hours=3)

    def ci(*runs: int) -> FailedChecks:
        """The same commit, with these runs as the last attempt of each check that failed."""
        pr = broken(createdAt=opened)
        rows = [{"databaseId": run, "conclusion": "FAILURE"} for run in runs]
        rows.append({"databaseId": 99, "conclusion": "SUCCESS"})
        last = {"oid": pr["headRefOid"], "statusCheckRollup": {"contexts": {"nodes": rows}}}
        github(monkeypatch, [{**pr, "runs": {"nodes": [{"commit": last}]}}])
        found = tuple(
            FailedCheck(name=f"job {run % 10}", result="failed", log="E", url=f"/{run}")
            for run in runs
        )
        failing(monkeypatch, *found)
        mark = repo_groups.mark([personal.by_alias("client")])
        return FailedChecks(
            head=pr["headRefOid"], checks=found, project="client", number=20, marks={"client": mark}
        )

    choose(None, topics=("ci",), logs=True)
    asked.return_value = answer({**SAID, "fix": FIX})
    with server() as ui:
        ci(1)
        ui.check.run(asked=True)
        [first] = ui.refresh().brief.heads_up
        # A slower check fails as well. The first failure still has the same cause.
        failed = ci(1, 2)
        assert ui.refresh().brief.heads_up == (first,)
        assert ui.check.advise(failed).advice == first.advice
        assert ui.check.advise(failed.model_copy(update={"number": 21})).advice is None
        stale = failed.model_copy(update={"marks": {"client": "0" * 8}})
        assert ui.check.advise(stale).advice is None
        wide_marks = {**failed.marks, "twin": "1" * 8}
        shared = first.model_copy(
            update={"projects": ("client", "twin"), "marks": wide_marks, "together": True}
        )
        ui.check._kept = (shared,)
        assert ui.check.advise(failed).advice is None
        allowed = failed.model_copy(update={"marks": wide_marks})
        assert ui.check.advise(allowed).advice == first.advice
        ui.check._kept = (first,)
        ui.check.run(asked=True)
        assert ui.check.status().note == "Nothing new." and asked.call_count == 1
        if dismissed:
            visits.dismiss(first.key)
        # Someone ran the first one again.
        failed = ci(11, 2)
        assert not ui.refresh().brief.heads_up and not ui.check.advise(failed).advice
        asked.return_value = answer({**SAID, "fix": {**FIX, "cause": "Another cause."}})
        ui.check.run(asked=True)
        [again] = ui.refresh().brief.heads_up
        assert asked.call_count == 2 and again.advice and again.advice.cause == "Another cause."


@pytest.mark.parametrize(
    "fix",
    [
        None,
        {**FIX, "cause": " "},
        {**FIX, "cause": "x" * 700},
        {**FIX, "instruction": "x" * 5000},
        {**FIX, "instruction": "Fix\x1b[2Jit"},
    ],
)
def test_an_unusable_fix_leaves_the_heads_up(
    asked: Mock, monkeypatch: pytest.MonkeyPatch, fix: dict[str, str] | None
) -> None:
    failing(monkeypatch)
    asked.return_value = answer({**SAID, "fix": fix})
    choose(topics=("ci",), logs=True)
    with server() as ui:
        ui.check.run(asked=True)
        [item] = ui.refresh().brief.heads_up
        assert item.title == SAID["title"] and item.advice is None


def test_output_that_does_not_fit_is_named(asked: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    long = [FailedCheck(name=f"job {n}", result="failed", log=str(n) * 8000) for n in range(4)]
    failing(monkeypatch, *long, FailedCheck(name="vercel", result="failed", summary="No memory"))
    choose(topics=("ci",), logs=True)
    with server() as ui:
        ui.check.run(asked=True)
        [row] = sent_to(asked)["subjects"]
        assert [check["name"] for check in row["failed"]["checks"]] == ["job 0", "job 1", "vercel"]
        assert row["failed"]["not_shown"] == ["job 2", "job 3"]
        # A check that GitHub does not explain is still worth a look.
        monkeypatch.setattr(cockpit, "failed_checks", Mock(side_effect=OSError))
        heads_up._save(heads_up.CheckRecord(choice=heads_up._load().choice))
        ui.check.run(asked=True)
        assert "failed" not in sent_to(asked)["subjects"][0]
