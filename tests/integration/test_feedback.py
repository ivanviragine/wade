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
from tests.integration.test_delivery import BLOCK, CLI, SUBMIT, Host, invoke, response
from wade.git import candidate
from wade.models.recipe import AcceptedPlan
from wade.models.run import Finding, ReviewReport
from wade.providers import delivery as github
from wade.services import approval, task_status
from wade.services.approval import confirm_action
from wade.services.delivery import records, steps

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
        "line": 1,
        "diffSide": "RIGHT",
        "last": {"nodes": [{"viewerDidAuthor": False}]},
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
        self.replies: list[tuple[str, str]] = []
        self.races: dict[str, str] = {}
        self.race = ""
        self.start = host.saved().head
        self.paginate = False

    def request(self, args: list[str], *, input_text: str, timeout: int) -> Mock:
        payload = json.loads(input_text)
        query, data = payload["query"], payload["variables"]
        if "addPullRequestReviewThreadReply(" in query:
            entry = next(i for i in self.items if i["id"] == data["id"])
            self.replies.append((data["id"], data["body"]))
            if self.race == "crossed":
                entry["comments"]["nodes"].append(comment(23))
            if self.race != "failure":
                said = {**comment(30), "body": data["body"], "author": {"login": "dev"}}
                entry["comments"]["nodes"].append(said)
                entry["last"] = {"nodes": [{"viewerDidAuthor": True}]}
            if self.race in ("failure", "timeout"):
                raise subprocess.TimeoutExpired(args, timeout)
            return Mock(stdout=json.dumps({"data": {}}))
        race = self.races.get(data.get("id"), self.race)
        if "resolveReviewThread(" in query:
            key = data["id"]
            self.writes.append(key)
            if key not in dict(self.replies):  # The developer can resolve what they answered.
                # The mutation must be strictly downstream of both review and push.
                head = self.host.pull["headRefOid"]
                assert self.host.review.call_count > 0 and head != self.start
                assert candidate.branch_tip(self.host.root, "wade/42") == head
            entry = next(i for i in self.items if i["id"] == key)
            if race not in ("failure", "unresolved"):
                entry.update(isResolved=True, viewerCanResolve=False)
            if race == "during":
                entry["comments"]["nodes"].append(comment(22))
            if race in ("failure", "timeout"):
                raise subprocess.TimeoutExpired(args, timeout)
            return Mock(
                stdout=json.dumps({"data": {"resolveReviewThread": {"thread": {"id": key}}}})
            )
        if "reviewThreads(" in query:
            assert data["id"] == self.host.pull["id"]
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
            entry = next(i for i in self.items if i["id"] == data["id"])
            if race == "before":
                entry["comments"]["nodes"].append(comment(21))
            node = {**entry, "pullRequest": self.host.pull}
            if data.get("commentsAfter") == "next":
                node["comments"] = {"nodes": [comment(51)], "pageInfo": {"hasNextPage": False}}
            if race == "head":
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


def test_feedback_on_a_replacement_pr_does_not_use_the_previous_writer(
    host: Host, reviews: Conversations
) -> None:
    host.pull["id"] = "replacement"
    text = invoke(*ARGS, "--preview")
    assert "No managed checkout" in text and "Correction recipe" not in text
    assert "rounds left" not in text
    assert not reviews.writes
    host.prompt.assert_not_called()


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
        context.setattr(approval, "confirm_action", confirm_action)
        terminal = invoke("feedback", "--recipe", "feature", code=1)
        assert "WADE_DECISION=" in terminal and "--recipe feature" in terminal
        assert "Check local report" not in invoke("resume", "--pr", "107", "--json")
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
if {SUBMIT} --fixed '1=incomplete' --dispute '1=twice' > ../invalid 2>&1; then exit 11; fi
{SUBMIT} --fixed '1=fixed' --dispute '2=guard already present' --fixed '3=tested' > ../answer
{SUBMIT} > ../again
""",
    )
    output = invoke(*ARGS, "--edit", "--recipe", "feature")
    now = host.saved()
    assert now.id != saved.id and now.pr == saved.pr and now.phase == "published", output
    assert now.checkout == saved.checkout and now.branch == saved.branch
    assert now.preview.recipe.name == "feature" and now.preview.recipe.implementation_review
    assert now.preview.recipe.implementation_review.max_rounds == 2
    assert now.preview.recipe.pr_review == saved.preview.recipe.pr_review
    assert "Fresh PR review optional" in output
    assert now.reply and "rounds left" not in now.reply.message
    assert reviews.writes == ["T1"]
    assert "disputed" in output and "guard already present" in output and "0 rounds left" in output
    assert now.feedback and now.feedback.outcomes == {
        "T1": "resolved",
        "T2": "disputed",
        "report/local/1": "addressed",
    }
    stats = json.loads(invoke("stats", "--offline", "--json"))
    correction, original = stats["samples"]
    assert correction["kind"] == "feedback" and original["kind"] == "implementation"
    review = original["reviews"][-1]
    assert (
        review["revised"]
        and review["resolved_threads"] == review["addressed"] == 1
        and review["disputed"] == 1
    )
    assert correction["reviews"][-1]["rounds"] == 0
    assert "guard already present" not in json.dumps(stats)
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


def test_local_finding_left_pending_survives_another_commit(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = host.saved()
    assert saved.head
    report = ReviewReport(
        id="local",
        head=saved.head,
        findings=(Finding(description="Check local report", paths=("fix.py",), blocking=True),),
    )
    records.pr_budget(PR, saved.preview.recipe.pr_review, spend_on=saved.head, report=report)
    fake_writer(
        host.root, monkeypatch, f"echo correction > fix.py\n{SUBMIT} --fixed '1=fixed' > ../done\n"
    )
    output = invoke(*ARGS)
    assert "report/local/1 · pending" in output
    [remaining] = json.loads(invoke(*ARGS, "--json"))["items"]
    assert remaining["id"] == "report/local/1" and remaining["outdated"]
    retry = ReviewReport(id="retry", head=saved.head, findings=())
    records.pr_budget(PR, None, report=retry)
    assert not json.loads(invoke(*ARGS, "--json"))["items"]
    assert not any(
        "report/local/1" in line for step in steps.build(host.saved()) for line in step.lines
    )


def test_park_correction_then_resume_by_pr(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = host.saved()
    plan = AcceptedPlan(
        task=first.preview.key,
        scope_digest=first.preview.scope_digest,
        content="Limit retries by key",
        base_branch=first.preview.target.base,
    )
    first.preview = first.preview.model_copy(update={"plan": plan})
    records.save(first)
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
    completed = host.saved()
    assert completed.id == saved.id and completed.phase == "published"
    assert completed.feedback
    assert completed.feedback.unanswered == {
        item.id: item.revision for item in completed.feedback.items[1:]
    }
    for item in completed.feedback.items[1:]:
        assert (item.url or item.id) in output and item.id not in completed.feedback.outcomes
    assert "Full review" in host.review.call_args.args[0].prompt
    assert (
        plan.content in host.review.call_args.args[0].prompt and host.saved().preview.plan == plan
    )
    assert [a.stage for a in host.saved().attempts] == ["writer", "writer", "implementation_review"]
    host.prompt.assert_called_once()


def test_resolution_checks_each_thread_after_the_same_push(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    reviews.items = [point(n) for n in range(1, 6)]
    reviews.races = {
        "T1": "before",
        "T2": "during",
        "T3": "timeout",
        "T4": "failure",
        "T5": "head",
    }
    answers = " ".join(f"--fixed '{n}=guard added'" for n in range(1, 6))
    fake_writer(host.root, monkeypatch, f"echo better > fix.py\n{SUBMIT} {answers} > ../result\n")
    out = invoke(*ARGS)
    run = host.saved()
    assert run.phase == "published", out
    assert sorted(reviews.writes) == ["T2", "T3", "T4"]
    assert run.feedback and run.feedback.outcomes == {
        "T1": "changed",
        "T2": "changed",
        "T3": "resolved",
        "T4": "unconfirmed",
        "T5": "unconfirmed",
    }
    assert "changed" in out and "resolved" in out and "unconfirmed" in out
    pending = {item["id"]: item for item in json.loads(invoke(*ARGS, "--json"))["items"]}
    assert "Check case 21" in pending["T1"]["text"] and not pending["T1"]["resolved"]
    assert "Check case 22" in pending["T2"]["text"] and pending["T2"]["resolved"]
    assert "T3" not in pending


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
    assert current.feedback and bool(current.publication.reviewed_base) is not changed
    assert current.head == prior.head and host.mutations == mutations
    report = json.loads(invoke("stats", "--offline", "--json"))
    assert report["totals"]["delivered"] == 1 and report["totals"]["samples"] == 2
    response, original = report["samples"]
    assert response["delivered"] is None and response["feedback"] == {"disputed": 1}
    assert response["reviews"][-1]["result"] == "skipped"
    assert original["reviews"][-1]["disputed"] == 1
    assert not original["reviews"][-1]["revised"]
    assert not reviews.writes and not host.review.called


def test_conversation_approval_follows_the_exact_feedback(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    monkeypatch.setattr(approval, "confirm_action", confirm_action)
    fake_writer(host.root, monkeypatch, "touch ../wrong-launch")
    pending = invoke(*ARGS, code=1).split("WADE_DECISION=")[1].split()[0]
    reviews.items[0]["comments"]["nodes"][0]["body"] = "A different request"
    monkeypatch.setenv("WADE_DECISION", pending)
    updated = invoke(*ARGS, code=1)
    assert "WADE_DECISION=" in updated and pending not in updated
    assert not (host.root.parent / "wrong-launch").exists()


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
    reviews.items.append(point(2))
    monkeypatch.setattr("wade.ui.prompts.is_tty", lambda: True)
    menus = Mock(side_effect=[[1], []])
    monkeypatch.setattr("wade.ui.prompts.multi_select", menus)
    fake_writer(
        host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} --fixed '1=done' > ../answer\n"
    )
    out = invoke(*ARGS, "--edit")
    choices = menus.call_args_list[0].args[1]
    assert "Check case 2" in choices[1] and menus.call_args_list[1].args[1] == [choices[1]]
    assert "1. reviewer: Check case 2" in out
    assert "Updated draft" in out and host.pull["isDraft"] and not reviews.writes
    assert "markPullRequestReadyForReview" not in host.mutations


def test_review_requires_a_real_change_and_a_complete_conversation(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    reviews.items[0]["comments"]["pageInfo"]["hasNextPage"] = True
    assert "incomplete" in invoke(*ARGS, "--json", code=1)
    host.prompt.assert_not_called()
    reviews.items[0]["comments"]["pageInfo"]["endCursor"] = "next"
    item = json.loads(invoke(*ARGS, "--json"))["items"][0]
    assert "Check case 51" in item["text"]
    assert github.thread(github.read(PR), "T1").revision == item["revision"]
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


def test_internal_disagreement_preserves_the_ready_pr(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.review.side_effect = [response(BLOCK), response(BLOCK)]
    before = host.saved()
    fake_writer(
        host.root,
        monkeypatch,
        f"""
echo revised > fix.py
{SUBMIT} --fixed '1=case covered' > ../first-reply
{SUBMIT} --explain 'Assertion on line 4' > ../second-reply
""",
    )
    out = invoke(*ARGS)
    run = host.saved()
    assert "Disputed findings on a ready PR" in out and run.phase == "parked", out
    assert run.submission and run.submission.responses[0].evidence == "case covered"
    assert "Assertion on line 4" in host.review.call_args.args[0].prompt
    assert host.review.call_count == 2 and run.attempts[-1].focused
    assert candidate.branch_tip(host.root, run.branch) == before.head and run.head != before.head
    assert not reviews.writes and host.pull["isDraft"] is False


def test_unmanaged_inspection_and_choice_without_a_writer(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = github.read(PR)
    second = first.model_copy(
        update={"key": PR.model_copy(update={"number": 108}), "url": first.url[:-1] + "8"}
    )
    monkeypatch.setattr(github, "open_for_branch", lambda *_: (first, second))
    monkeypatch.setattr("wade.ui.prompts.is_tty", lambda: False)
    assert json.loads(invoke("feedback", "--json"))["choices"] == [first.url, second.url]
    assert "Several open PRs" in invoke("feedback", code=1)
    monkeypatch.setattr(github, "read", lambda *_: second)
    data = json.loads(invoke("feedback", "--pr", "108", "--json"))
    assert data["items"][0]["id"] == "T1" and data["remaining"] == 0
    assert "No managed checkout" in invoke("feedback", "--pr", "108")
    host.prompt.assert_not_called()
    assert not host.review.called and not reviews.writes


@pytest.mark.parametrize("edit_body", [False, True])
def test_disputes_cannot_move_the_reviewed_base(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch, edit_body: bool
) -> None:
    original = host.saved()
    # Every path from the intervening merge is cited by a reviewer, so path
    # checks alone would incorrectly authorize a narrow assessment.
    reviews.items.append({**point(2), "path": "reviewed.py"})
    test_delivery.change_base(host, "reviewed.py", "change from another PR\n")
    fake_writer(host.root, monkeypatch, f"{SUBMIT} --dispute '1=covered' --dispute '2=elsewhere'\n")
    original_verify = github.threads
    calls = 0

    def update_after_approval(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        rows = original_verify(*args, **kwargs)
        calls += 1
        if edit_body and calls == 2:
            host.pull["body"] = "Human update"
        return rows

    monkeypatch.setattr(github, "threads", update_after_approval)
    output = invoke(*ARGS)
    previous = host.saved()
    assert previous.phase == "published" and "disputed" in output
    if edit_body:
        assert host.pull["body"] == "Human update"
    assert previous.trusted and previous.trusted.revision != original.preview.target.revision
    assert not host.review.called
    # The teammate's new description is the basis for the next publication.
    fake_writer(
        host.root,
        monkeypatch,
        f"echo corrected > fix.py\n{SUBMIT} --fixed '1=new case' --dispute '2=elsewhere'\n",
    )
    assert "Ready for review" in invoke(*ARGS)
    assert "Full review" in host.review.call_args.args[0].prompt
    if edit_body:
        assert "Human update" in str(host.pull["body"])
    assert previous.publication.reviewed_base == original.preview.target.revision
    assert host.saved().publication.reviewed_base == previous.trusted.revision


def test_changed_pr_readiness_needs_a_decision_only_once(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = host.saved()

    def change(req: api.AskRequest) -> api.AskResult:
        host.pull["isDraft"] = True
        return response(PASS)

    host.review.side_effect = change
    fake_writer(host.root, monkeypatch, f"echo update > fix.py\n{SUBMIT} --fixed '1=test added'\n")
    assert "keep it draft" in invoke(*ARGS)
    assert host.saved().phase == "decision" and not reviews.writes
    assert candidate.branch_tip(host.root, original.branch) == original.head
    assert "Updated draft" in invoke("resume", "--pr", "107")
    assert host.prompt.call_count == 2 and host.review.call_count == 1
    assert host.pull["isDraft"] and reviews.writes == ["T1"]
    # The reviewed commit covers the task. Only the live PR can prove readiness.
    assert host.saved().publication.covers_task
    with pytest.raises(ValueError, match="state"):
        task_status._delivered(host.saved(), merged=False)
    host.pull["isDraft"] = False
    task_status._delivered(host.saved(), merged=False)


def test_dispute_with_empty_local_commit_preserves_the_checkout(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = host.saved()
    fake_writer(
        host.root,
        monkeypatch,
        f"git commit --allow-empty -m local\n{SUBMIT} --dispute '1=case covered' > ../empty\n",
    )
    assert "no net change" in invoke(*ARGS)
    run = host.saved()
    assert run.phase == "parked" and run.head != first.head
    assert test_delivery.git(run.checkout, "log", "-1", "--format=%s") == "local"
    assert candidate.branch_tip(host.root, run.branch) == first.head and not reviews.writes


def test_reverted_fix_after_sync_cannot_resolve_a_thread(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = host.saved()
    test_delivery.change_base(host, "new_feature.py", "base change\n")
    host.review.side_effect = [response(BLOCK), response(PASS)]
    fake_writer(
        host.root,
        monkeypatch,
        f"""
echo patch > fix.py
{SUBMIT} --fixed '1=patched' > ../reviewed
test -e new_feature.py
echo first > fix.py
{SUBMIT} --fixed '1=corrected' > ../reverted
""",
    )
    invoke(*ARGS)
    assert "claimed fix" in (host.root.parent / "reverted").read_text()
    assert host.review.call_count == 1 and not reviews.writes
    assert candidate.branch_tip(host.root, first.branch) == first.head


def test_explanation_after_parking_rechecks_the_actual_readiness(
    host: Host, reviews: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.pull["isDraft"] = True
    host.review.return_value = response(BLOCK)
    fake_writer(
        host.root,
        monkeypatch,
        f"""
echo changed > fix.py
{SUBMIT} --fixed '1=tested retries' > ../decision
{CLI} park --next 'Discuss the internal finding' > ../paused
""",
    )
    invoke(*ARGS)
    assert host.saved().phase == "parked"
    host.pull["isDraft"] = False
    fake_writer(
        host.root,
        monkeypatch,
        f"{SUBMIT} --explain 'Retry is tested in the first case' > ../result\n",
    )
    out = invoke("resume", "--pr", "107")
    assert "Disputed findings on a ready PR" in out
    assert not host.pull["isDraft"] and host.review.call_count == 2 and not reviews.writes
    assert "tested retries" in host.review.call_args.args[0].prompt
