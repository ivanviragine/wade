"""Exercise the real feedback CLI, including the child writer and a bare Git remote."""

from __future__ import annotations

import json
import subprocess
from typing import Any
from unittest.mock import Mock

import pytest
from crossby import api

from tests.integration import test_delivery
from tests.integration.delivery_project import PASS, PR, fake_writer
from tests.integration.test_delivery import CLI, SUBMIT, Host, invoke, response
from wade.git import candidate
from wade.models.run import Finding, ReviewReport
from wade.providers import delivery as github
from wade.services import approval
from wade.services.delivery import records

host = test_delivery.host
ARGS = ("feedback", "--pr", "107")


def comment(n: int) -> dict[str, Any]:
    return {
        "id": f"C{n}",
        "url": f"https://github.com/example/test/pull/107#discussion_r{n}",
        "body": f"Check case {n}",
        "author": {"login": "reviewer"},
    }


def point(n: int) -> dict[str, Any]:
    return {
        "id": f"T{n}",
        "path": "fix.py",
        "isOutdated": False,
        "isResolved": False,
        "viewerCanResolve": True,
        "comments": {"nodes": [comment(n)], "pageInfo": {"hasNextPage": False}},
    }


class Conversations:
    def __init__(self, host: Host) -> None:
        self.host = host
        self.items = [point(1)]
        self.writes: list[str] = []
        self.calls = 0
        self.race = ""
        self.start = host.saved().head
        self.paginate = False

    def request(self, args: list[str], *, input_text: str, timeout: int) -> Mock:
        payload = json.loads(input_text)
        query, data = payload["query"], payload["variables"]
        if "resolveReviewThread(" in query:
            key = data["id"]
            self.writes.append(key)
            # The mutation must be strictly downstream of both review and push.
            assert self.host.review.call_count > 0
            assert self.host.pull["headRefOid"] != self.start
            assert candidate.branch_tip(self.host.root, "wade/42") == self.host.pull["headRefOid"]
            entry = next(i for i in self.items if i["id"] == key)
            if self.race != "failure":
                entry.update(isResolved=True, viewerCanResolve=False)
            if self.race == "during":
                entry["comments"]["nodes"].append(comment(22))
            if self.race in ("failure", "timeout"):
                raise subprocess.TimeoutExpired(args, timeout)
            return Mock(
                stdout=json.dumps({"data": {"resolveReviewThread": {"thread": {"id": key}}}})
            )
        if "reviewThreads(" in query:
            assert data["id"] == "pr"
            more = self.paginate and not data["after"]
            rows = self.items[:1] if more else self.items[1:] if self.paginate else self.items
            node = {
                **self.host.pull,
                "reviewThreads": {
                    "nodes": rows,
                    "pageInfo": {"hasNextPage": more, "endCursor": "A"},
                },
            }
        elif "PullRequestReviewThread" in query:
            self.calls += 1
            entry = next(i for i in self.items if i["id"] == data["id"])
            if self.race == "before" and self.calls == 1:
                entry["comments"]["nodes"].append(comment(21))
            node = {**entry, "pullRequest": self.host.pull}
            if self.race == "head":
                node["pullRequest"] = {**self.host.pull, "headRefOid": "b" * 40}
        else:
            return self.host.request(args, input_text=input_text, timeout=timeout)
        return Mock(stdout=json.dumps({"data": {"node": node}}))


@pytest.fixture
def reviews(host: Host, monkeypatch: pytest.MonkeyPatch) -> Conversations:
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../initial\n")
    assert "Ready for review" in invoke("implement", "42")
    result = Conversations(host)
    monkeypatch.setattr(github, "run", result.request)
    host.review.reset_mock()
    host.prompt.reset_mock()
    return result


def test_selected_feedback_round_trip_and_report_preserve_budget(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = host.saved()
    assert saved.head
    reviews.items.extend((point(2), point(3)))
    reviews.paginate = True
    report = ReviewReport(
        id="local",
        head=saved.head,
        findings=(Finding(description="Check local report", paths=("fix.py",), blocking=True),),
    )
    budget = records.pr_budget(
        PR, saved.preview.recipe.pr_review, spend_on=saved.head, report=report
    )
    host.pull["body"] = "Keep my release note\n\n" + str(host.pull["body"])
    with monkeypatch.context() as context:
        context.chdir(saved.checkout)
        preview = json.loads(invoke("feedback", "--json"))
        assert [i["id"] for i in preview["items"]] == ["T1", "T2", "T3", "report/local/1"]
        assert preview["remaining"] == 0 and "saved" not in preview
        context.setattr(approval, "can_confirm", lambda: False)
        assert "separate terminal" in invoke("feedback")
    host.prompt.assert_not_called()
    assert host.saved().id == saved.id
    monkeypatch.setattr("wade.ui.prompts.is_tty", lambda: True)
    monkeypatch.setattr("wade.ui.prompts.multi_select", Mock(side_effect=[[0, 1, 3], [0, 1]]))

    def review(req: api.AskRequest) -> api.AskResult:
        folder = req.readable_dirs[0]
        assert "Correction review" in req.prompt and "Check local report" in req.prompt
        assert "Check case 3" not in req.prompt and "guard already present" in req.prompt
        assert "-first" in (folder / "corrections.diff").read_text()
        assert "first" not in (folder / "candidate.diff").read_text()
        return response(PASS)

    host.review.side_effect = review
    fake_writer(
        host.root,
        monkeypatch,
        f"""
printf '%s' "$*" > ../prompt
echo corrected > fix.py
if {SUBMIT} --fixed '1=incomplete' > ../invalid 2>&1; then exit 11; fi
{SUBMIT} --fixed '1=fixed' --dispute '2=guard already present' --fixed '3=tested' > ../answer
{SUBMIT} > ../again
""",
    )
    output = invoke(*ARGS, "--edit")
    now = host.saved()
    assert now.id != saved.id and now.pr == saved.pr and now.phase == "published", output
    assert now.checkout == saved.checkout and now.branch == saved.branch
    assert reviews.writes == ["T1"] and reviews.calls == 2
    assert "disputed" in output and "guard already present" in output and "0 rounds left" in output
    assert now.feedback and now.feedback.outcomes == {
        "T1": "resolved",
        "T2": "disputed",
        "report/local/1": "addressed",
    }
    assert records.pr_budget(PR, None) == budget
    assert host.pull["isDraft"] is False and "Keep my release note" in str(host.pull["body"])
    assert host.mutations.count("createPullRequest") == 1
    host.prompt.assert_called_once()
    assert "unchanged threads 1, 2" in host.prompt.call_args.args[0]
    assert host.review.call_count == 1 and now.checks[-1].passed
    folder = host.root.parent
    assert "Respond once" in (folder / "invalid").read_text()
    assert (folder / "again").read_bytes() == (folder / "answer").read_bytes()
    assert "Check local report" in (folder / "prompt").read_text()
    follow = json.loads(invoke(*ARGS, "--json"))
    assert [i["id"] for i in follow["items"]] == ["T2", "T3"]
    assert "guard already present" in str(follow["previous"])


def test_park_correction_then_resume_by_pr(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = host.saved()
    fake_writer(
        host.root,
        monkeypatch,
        f"echo corrected > fix.py\n{CLI} park --next 'Finish correction' > ../paused\n",
    )
    output = invoke(*ARGS)
    saved = host.saved()
    assert saved.feedback and saved.phase == "parked" and saved.id != first.id, output
    continuation = invoke(*ARGS)
    assert "resume --pr 107" in continuation and str(saved.checkout) in continuation
    assert json.loads(invoke(*ARGS, "--json"))["active"] == saved.id
    assert not reviews.writes and not host.review.call_count
    fake_writer(
        host.root,
        monkeypatch,
        f"echo tests > regression.py\n{SUBMIT} --fixed '1=covered by test' > ../done\n",
    )
    output = invoke("resume", "--pr", "107")
    assert "resolved" in output and reviews.writes == ["T1"]
    assert host.saved().id == saved.id and host.saved().phase == "published"
    assert "Full review" in host.review.call_args.args[0].prompt
    assert [a.stage for a in host.saved().attempts] == ["writer", "writer", "implementation_review"]
    host.prompt.assert_called_once()


@pytest.mark.parametrize("event", ["before", "during", "timeout", "failure", "head"])
def test_resolution_checks_live_replies_and_ownership(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch, event: str
) -> None:
    reviews.race = event
    fake_writer(
        host.root,
        monkeypatch,
        f"echo better > fix.py\n{SUBMIT} --fixed '1=guard added' > ../result\n",
    )
    out = invoke(*ARGS)
    assert host.saved().phase == "published", out
    assert reviews.writes == ([] if event in ("before", "head") else ["T1"])
    if event in ("before", "during"):
        assert "changed" in out
        pending = json.loads(invoke(*ARGS, "--json"))
        assert len(pending["items"]) == 1 and "Check case 2" in pending["items"][0]["text"]
        assert pending["items"][0]["resolved"] == (event == "during")
    elif event == "timeout":
        assert "resolved" in out and "unconfirmed" not in out
    else:
        assert "unconfirmed" in out


@pytest.mark.parametrize("changed", [False, True])
def test_dispute_only_does_not_change_pr(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch, changed: bool
) -> None:
    prior = host.saved()
    if changed:
        tasks = host.root / "ISSUES.md"
        tasks.write_text(tasks.read_text().replace("one retry", "two retries"))
    mutations = list(host.mutations)
    fake_writer(
        host.root, monkeypatch, f"{SUBMIT} --dispute '1=case covered by regression' > ../answer\n"
    )
    out = invoke(*ARGS)
    assert "disputed" in out and "case covered" in out
    current = host.saved()
    assert current.phase == "published" and current.publication.covers_task is not changed
    assert current.feedback and bool(current.feedback.base_revision) is not changed
    assert current.head == prior.head and host.mutations == mutations
    assert not reviews.writes and not host.review.called


def test_approval_rechecks_selection(host: Host, reviews: Conversations) -> None:
    before = host.saved()

    def change(*_: str) -> bool:
        reviews.items[0]["comments"]["nodes"].append(comment(2))
        return True

    host.prompt.side_effect = change
    assert "feedback changed" in invoke(*ARGS, code=1)
    assert host.saved().id == before.id and not reviews.writes


def test_draft_and_unapproved_threads_stay_unchanged(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.pull["isDraft"] = True
    monkeypatch.setattr("wade.ui.prompts.is_tty", lambda: True)
    monkeypatch.setattr("wade.ui.prompts.multi_select", Mock(side_effect=[[0], []]))
    fake_writer(
        host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} --fixed '1=done' > ../answer\n"
    )
    out = invoke(*ARGS, "--edit")
    assert "Updated draft" in out and host.pull["isDraft"] and not reviews.writes
    assert "markPullRequestReadyForReview" not in host.mutations


def test_review_requires_a_real_change_and_a_complete_conversation(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    reviews.items[0]["comments"]["pageInfo"]["hasNextPage"] = True
    assert "incomplete" in invoke(*ARGS, "--json", code=1)
    host.prompt.assert_not_called()
    reviews.items[0]["comments"]["pageInfo"]["hasNextPage"] = False
    fake_writer(
        host.root,
        monkeypatch,
        f"""
{SUBMIT} --fixed '1=already fixed' > ../missing
{SUBMIT} > ../same
echo real-change > fix.py
{SUBMIT} --fixed '1=added retry' > ../updated
""",
    )
    out = invoke(*ARGS)
    parent = host.root.parent
    assert "claimed fix" in (parent / "missing").read_text()
    assert (parent / "missing").read_bytes() == (parent / "same").read_bytes()
    assert "resolved" in out and reviews.writes == ["T1"]
    assert host.review.call_count == 1 and host.saved().phase == "published"
