"""Suggestions for open review comments, and replies that the developer posts from the page."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID

from tests.integration import test_delivery_status, test_pr_coordination, test_work_page
from tests.integration.test_cockpit_actions import browser, refresh
from tests.integration.test_feedback import Conversations, comment, point
from tests.integration.test_pr_coordination import GitHub
from wade.models.activity import Exclusions
from wade.models.run import Feedback, FeedbackItem
from wade.providers import delivery as github
from wade.services import comment_advice, personal
from wade.services.cockpit_server import CockpitServer
from wade.services.delivery import feedback
from wade.services.delivery.records import DeliveryError

host = test_pr_coordination.host
site = test_pr_coordination.site
talk = test_work_page.talk


def opinion(number: int, verdict: str = "fix", text: str = "Do it.") -> dict[str, Any]:
    text = "" if verdict == "decide" else text
    return {"number": number, "verdict": verdict, "why": f"Reason {number}.", "text": text}


def said(*comments: dict[str, Any]) -> api.AskResult:
    return api.AskResult(
        status=api.AskStatus.SUCCEEDED,
        duration_seconds=1,
        delivery="prompt",
        provenance=api.CliProvenance(tool=AIToolID.CLAUDE),
        output=api.JsonOutput(value={"comments": list(comments)}),
    )


def sent_to(model: Mock) -> list[dict[str, Any]]:
    """The comments in the last call, exactly as the assistant received them."""
    prompt = model.call_args.args[0].prompt
    found = json.loads(prompt[prompt.index('{"pr":') :])["comments"]
    assert isinstance(found, list)
    return found


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    model = Mock(return_value=said(opinion(1), opinion(2, "push_back"), opinion(3, "decide")))
    monkeypatch.setattr(
        api,
        "preflight",
        Mock(return_value=Mock(unmet=(), provenance=api.CliProvenance(tool=AIToolID.CLAUDE))),
    )
    monkeypatch.setattr(api, "ask", model)
    monkeypatch.setattr(api, "record_usage_attempt", Mock())
    return model


class Page:
    """The PR's page: the same requests that the browser makes."""

    def __init__(self, tab: Any, run: str) -> None:
        self.tab, self.at = tab, {"project": "client", "run": run}

    def read(self) -> dict[str, Any]:
        found = self.tab.post("/api/feedback", json=self.at).raise_for_status().json()
        assert isinstance(found, dict)
        return found

    def suggest(self) -> Any:
        return self.tab.post("/api/comments", json={"action": "suggest", **self.at})

    def reply(self, number: int, text: str = "It is covered.", **more: object) -> Any:
        found = self.read()
        item = found["items"][number]
        body = {"action": "reply", **self.at, "head": found["head"], "text": text}
        body |= {"id": item["id"], "revision": item["revision"], **more}
        return self.tab.post("/api/comments", json=body)


@pytest.fixture
def visit(
    site: GitHub, talk: Conversations, monkeypatch: pytest.MonkeyPatch
) -> Callable[[Callable[[Page], None]], None]:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)

    def go(work: Callable[[Page], None]) -> None:
        with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
            refresh(tab)
            work(Page(tab, site.host.saved().id))

    return go


Visit = Callable[[Callable[[Page], None]], None]


def test_a_click_sorts_the_open_comments(
    site: GitHub, talk: Conversations, visit: Visit, asked: Mock
) -> None:
    def work(page: Page) -> None:
        before = page.read()
        assert before["assistant"] == "Claude Code" and not before["suggestions"]
        assert before["excerpts"]["T1"]["lines"][0].startswith("fix")
        assert before["excerpts"]["T1"]["url"].endswith(f"/blob/{site.head}/fix.py#L1")
        asked.assert_not_called()  # Reading the page sends nothing.
        found = page.suggest().json()
        assert [(s["id"], s["verdict"], s["text"]) for s in found["suggestions"]] == [
            ("T1", "fix", "Do it."),
            ("T2", "push_back", "Do it."),
            ("T3", "decide", ""),
        ]
        assert {s["by"] for s in found["suggestions"]} == {"claude"}
        rows = sent_to(asked)
        assert [row["number"] for row in rows] == [1, 2, 3]
        assert rows[0]["conversation"] == "reviewer: Check case 1"
        assert rows[0]["code"].startswith("1 fix")  # The delivered file, with line numbers.
        # A reload keeps them, and a second click has nothing left to ask.
        assert page.read()["suggestions"] == found["suggestions"]
        assert page.suggest().json()["suggestions"] == found["suggestions"]
        assert asked.call_count == 1
        # A new reply ends one suggestion. Only that comment goes out again.
        site.host.pull["baseRefOid"] = "f" * 40
        talk.items[1]["comments"]["nodes"].append(comment(9))
        assert [s["id"] for s in page.read()["suggestions"]] == ["T1", "T3"]
        asked.return_value = said(opinion(1, "decide"))
        again = {s["id"]: s["verdict"] for s in page.suggest().json()["suggestions"]}
        assert again == {"T1": "fix", "T2": "decide", "T3": "decide"}
        [row] = sent_to(asked)
        assert "Check case 9" in row["conversation"]
        assert asked.call_args.args[0].inspection_range == "f" * 40 + ".." + site.head
        # Nothing went to GitHub, and nothing was saved.
        assert not talk.writes and not talk.replies
        # The line of a deletion counts in the old file, so the new one has no such place.
        talk.items[0]["diffSide"] = "LEFT"
        talk.items[0]["comments"]["nodes"].append(comment(11))
        page.suggest()
        [row] = sent_to(asked)
        assert row["line"] is None and row["code"] is None
        assert "T1" not in page.read()["excerpts"]
        talk.items[0]["diffSide"] = "RIGHT"
        # Without the commit on this computer there is no code, not an empty file.
        talk.items[0]["path"] = "gone.py"
        talk.items[0]["comments"]["nodes"].append(comment(10))
        page.suggest()
        [row] = sent_to(asked)
        assert row["paths"] == ["gone.py"] and row["code"] is None
        assert "Reason 1." not in "".join(
            path.read_text(errors="replace")
            for path in (site.host.root / ".git/.wade").rglob("*")
            if path.is_file()
        )

    visit(work)


def test_an_incomplete_answer_keeps_valid_threads(
    talk: Conversations, visit: Visit, asked: Mock
) -> None:
    answers = [
        said(opinion(1), opinion(2), {"number": 3}),
        said(opinion(1), opinion(2)),
        said(opinion(1), opinion(2), opinion(2)),
        said(opinion(1), opinion(2), opinion(3), opinion(4)),
        said(opinion(1), opinion(2), opinion(3, text="")),
        said(opinion(1), opinion(2), {**opinion(3, "decide"), "text": "Maybe."}),
        said(opinion(1), opinion(2), {**opinion(3), "why": " "}),
        said(opinion(1), opinion(2), opinion(3, text="Hide\x1b[31m this")),
        said(opinion(1), opinion(2), opinion(3, text="x" * 4001)),
    ]

    def work(page: Page) -> None:
        for index, answer in enumerate(answers):
            # Fresh thread IDs prevent earlier suggestions from answering this request.
            talk.items[:] = [point(3 * index + n) for n in (1, 2, 3)]
            asked.reset_mock()
            asked.return_value = answer
            rows = page.suggest().json()["suggestions"]
            assert rows[0]["by"] == "claude"
            pending = [row for row in rows if not row["by"]]
            asked.return_value = said(*(opinion(n + 1) for n in range(len(pending))))
            assert all(row["by"] for row in page.suggest().json()["suggestions"])
            if pending:
                assert len(sent_to(asked)) == len(pending)
            else:
                assert asked.call_count == 1

    visit(work)


def test_what_stays_on_this_computer_is_named(
    talk: Conversations, visit: Visit, asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    rules = Exclusions(paths=("secrets/**",))
    monkeypatch.setattr(personal, "exclusions", lambda _: rules)
    talk.items += [point(4), point(5), point(6)]
    talk.items[0]["path"] = "secrets/key.py"
    talk.items[1]["comments"]["nodes"][0]["body"] = "Same as in secrets/key.py"
    talk.items[2]["last"] = {"nodes": [{"viewerDidAuthor": True}]}
    talk.items[3]["comments"]["nodes"][0]["body"] = "x" * 9000
    talk.items[4]["line"] = None  # A comment on the whole file.
    monkeypatch.setattr(comment_advice, "_MOST", 1)
    asked.return_value = said(opinion(1))

    def inspect(req: api.AskRequest, **kwargs: object) -> api.AskResult:
        if asked.call_count == 1:
            full = (req.readable_dirs[0] / "thread-1.txt").read_text()
            assert "x" * 9000 in full
        return asked.return_value

    asked.side_effect = inspect

    def work(page: Page) -> None:
        found = {s["id"]: s for s in page.suggest().json()["suggestions"]}
        data = page.read()
        assert not {"T1", "T2", "T5"} & data["excerpts"].keys()
        assert not {"T1", "T2"} & set(data["quotable"])
        assert asked.call_count == 3
        request = asked.call_args_list[1].args[0]
        assert request.inspection_root and request.readable_dirs
        row = json.loads(request.prompt[request.prompt.index('{"pr":') :])["comments"][0]
        assert row["conversation"] == "reviewer: Check case 5" and row["code"] is None
        assert "secrets" not in asked.call_args.args[0].prompt
        assert found["T5"]["by"] == "claude"
        why = {key: s["why"] for key, s in found.items() if not s["by"]}
        assert "excluded file" in why["T1"] and why["T1"] == why["T2"]
        assert "You answered last" in why["T3"] and found["T4"]["by"] == "claude"
        assert found["T6"]["by"] == "claude"
        found = {s["id"]: s for s in page.suggest().json()["suggestions"]}
        assert found["T5"]["by"] == found["T6"]["by"] == "claude"
        assert sent_to(asked)[0]["conversation"] == "reviewer: Check case 6"

    visit(work)


def test_one_reading_at_a_time_and_none_after_a_new_commit(
    site: GitHub, visit: Visit, asked: Mock
) -> None:
    began, ready = threading.Event(), threading.Event()
    answer = asked.return_value

    def slow(*_: object, **__: object) -> api.AskResult:
        began.set()
        assert ready.wait(30)
        return answer

    asked.side_effect = slow

    def work(page: Page) -> None:
        replies: list[Any] = []
        first = threading.Thread(target=lambda: replies.append(page.suggest()))
        first.start()
        assert began.wait(30)
        second = page.suggest()
        assert second.status_code == 400 and "still reading" in second.json()["message"]
        ready.set()
        first.join()
        assert len(replies[0].json()["suggestions"]) == 3 and asked.call_count == 1

    visit(work)


def test_the_developer_posts_the_exact_reply(talk: Conversations, visit: Visit) -> None:
    def work(page: Page) -> None:
        text = "It is covered.\n\n    see test_retry"
        done = page.reply(1, text + "  \n")
        assert done.json()["message"] == "Posted. The thread stays open."
        assert talk.replies == [("T2", text)] and not talk.writes
        item = page.read()["items"][1]
        assert item["answered"] and not item["resolved"]
        # The page that was open before still shows the old conversation.
        late = page.reply(1, revision="0" * 64)
        assert late.status_code == 400 and "Read the new reply first" in late.json()["message"]
        assert "new commit" in page.reply(0, head="0" * 40).json()["message"]
        for bad in ("", " \n ", "Hide\x1b[31m this", "x" * 8001):
            assert page.reply(0, bad).status_code == 400
        assert page.reply(0, id="T99").status_code != 200
        assert len(talk.replies) == 1

    visit(work)


def test_a_reply_is_sent_once_and_confirmed(talk: Conversations, visit: Visit) -> None:
    def work(page: Page) -> None:
        talk.race = "timeout"
        assert "Posted" in page.reply(0).json()["message"]
        talk.race = "failure"
        refused = page.reply(1)
        assert refused.status_code == 400 and "did not confirm" in refused.json()["message"]
        assert [thread for thread, _ in talk.replies] == ["T1", "T2"]

    visit(work)


def test_a_reply_can_resolve_its_thread(talk: Conversations, visit: Visit) -> None:
    # Independent comments on one PR exercise the five mutation/readback outcomes.
    cases = [
        ("", "Posted, and the thread is resolved."),
        ("timeout", "Posted, and the thread is resolved."),
        ("unresolved", "Posted, but GitHub did not resolve the thread."),
        ("during", "Posted, but someone answered at the same moment."),
        ("crossed", "Posted, but someone answered just before you."),
    ]

    def work(page: Page) -> None:
        for number, (race, message) in enumerate(cases, start=1):
            talk.items[:] = [point(number)]
            talk.race = race
            done = page.reply(0, resolve=True)
            assert done.json()["message"].startswith(message), race
        assert talk.replies == [(f"T{i}", "It is covered.") for i in range(1, 6)]
        # Never resolve the last thread, whose new reply was not read.
        assert talk.writes == ["T1", "T2", "T3", "T4"]

    visit(work)


def test_records_without_the_new_fields_stay_readable() -> None:
    item = FeedbackItem(id="T1", source="github", revision="r", text="x", paths=("a.py",))
    chosen = Feedback(items=(item,), resolve=(), draft=False)
    saved = json.loads(chosen.model_dump_json())
    assert "notes" not in saved and not {"line", "answered"} & set(saved["items"][0])
    assert Feedback.model_validate(saved) == chosen
    assert "The developer read these points" not in feedback.instructions(chosen)


def test_a_selection_saved_by_an_earlier_build_can_still_continue(
    site: GitHub, talk: Conversations
) -> None:
    pr = site.host.saved().publication.confirmed
    assert pr
    items = github.threads(pr)
    assert items[0].line == 1
    old = tuple(item.model_copy(update={"line": None}) for item in items)
    feedback.verify_selection(Feedback(items=old, resolve=(), draft=False), pr)
    talk.items[0]["comments"]["nodes"].append(comment(9))
    with pytest.raises(DeliveryError, match="feedback changed"):
        feedback.verify_selection(Feedback(items=old, resolve=(), draft=False), pr)
