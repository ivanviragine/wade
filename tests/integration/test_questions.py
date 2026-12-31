"""A writer can park a question. Only the developer can send it or change permissions."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from typing import Any
from unittest.mock import Mock

import pytest

from tests.integration import test_delivery
from tests.integration.delivery_project import fake_writer
from tests.integration.test_delivery import CLI, CONFIG, SUBMIT, URL, Host, change_base, invoke
from tests.integration.test_delivery_status import register
from tests.integration.test_feedback import Conversations
from wade.providers import delivery as github
from wade.providers import issue_questions
from wade.services import approval
from wade.services.delivery import questions, records
from wade.ui import prompts

host = test_delivery.host
ISSUE = URL + "/issues/42"
QUESTION = "How many retries?"


def note(sender: str, text: str, **options: Any) -> dict[str, Any]:
    return {
        "id": "reply",
        "author": {"__typename": "User", "id": sender},
        "body": text,
        "createdAt": "2026-01-01T12:00:02Z",
        "lastEditedAt": None,
        "isMinimized": False,
        **options,
    }


class Discussion:
    def __init__(self, host: Host) -> None:
        self.host = host
        self.pull_request = host.request
        self.task = {
            "number": 42,
            "title": "Fix checkout",
            "state": "open",
            "body": "Limit retries.",
            "html_url": ISSUE,
            "labels": [{"name": "complexity:easy"}],
        }
        self.comments: list[dict[str, Any]] = []
        self.older: list[dict[str, Any]] = []
        self.recipient = "U"
        self.offline = False
        self.lost = False

    def get_task(self, args: list[str], **kwargs: Any) -> Mock:
        assert "repos/example/test/issues/42" in args and "PATCH" not in args
        if self.offline:
            return Mock(returncode=1, stdout="", stderr="offline")
        return Mock(returncode=0, stdout=json.dumps(self.task))

    def request(self, args: list[str], *, input_text: str, timeout: int) -> Mock:
        request = json.loads(input_text)
        query, values = request["query"], request["variables"]
        data: dict[str, Any]
        if "issue(number:42)" in query:
            issue = {"id": "I", "url": ISSUE, "parent": None}
            data = {"repository": {"nameWithOwner": "example/test", "issue": issue}}
        elif "user(login:" in query:
            assert values["login"].lower() == "alex"
            data = {"viewer": {"id": "me"}, "user": {"id": self.recipient, "login": "Alex"}}
        elif "addComment(" in query:
            assert values["input"]["subjectId"] == "I"
            item = note(
                "me",
                values["input"]["body"],
                id=f"Q{len(self.comments)}",
                url=ISSUE + "#issuecomment-2",
                createdAt="2026-01-01T12:00:01Z",
            )
            self.comments.append(item)
            if self.lost:
                raise subprocess.TimeoutExpired(args, timeout)
            data = {"addComment": {"commentEdge": {"node": item}}}
        elif "comments(last:50," in query:
            if self.offline:
                raise subprocess.TimeoutExpired(args, timeout)
            assert values["id"] == "I" and values["before"] in (None, "older")
            previous = values["before"] is None and bool(self.older)
            comments = {
                "nodes": self.older if values["before"] else self.comments,
                "pageInfo": {"hasPreviousPage": previous, "startCursor": "older"},
            }
            data = {"node": {"id": "I", "url": ISSUE, "state": "OPEN", "comments": comments}}
        else:
            return self.pull_request(args, input_text=input_text, timeout=timeout)
        return Mock(stdout=json.dumps({"data": data}))


def park(example: Host, monkeypatch: pytest.MonkeyPatch) -> str:
    fake_writer(
        example.root,
        monkeypatch,
        "echo partial > fix.py\n"
        f"{CLI} park --question '{QUESTION}' --next private --json > ../parked\n",
    )
    assert "parked" in invoke("implement", "42")
    state = json.loads(invoke("resume", "42", "--json"))
    assert state["scope_question"]["text"] == QUESTION
    example.prompt.reset_mock()
    return str(state["scope_question"]["tag"])


@pytest.fixture
def discussion(host: Host, monkeypatch: pytest.MonkeyPatch) -> Discussion:
    change_base(host, ".wade.yml", CONFIG.replace("name: markdown", "name: github"))
    issue = Discussion(host)
    monkeypatch.setattr("wade.providers.github.run", issue.get_task)
    monkeypatch.setattr(github, "run", issue.request)
    monkeypatch.setattr(prompts, "input_prompt", Mock(return_value=""))
    return issue


def test_large_launch_approval_survives_resume(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    park(host, monkeypatch)
    run = host.saved()
    large = "changed requirement" * 500_000
    run.approvals[0] = run.approvals[0].model_copy(update={"description": large})
    records.save(run)
    assert host.saved().approvals[0].description == run.approvals[0].description


def test_parked_question_accepts_a_local_answer_without_a_terminal(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    tag = park(host, monkeypatch)
    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    assert f"--question-id {tag} --answer" in invoke("resume", "42")
    stale = invoke("resume", "42", "--question-id", "earlier", "--answer", "Skip", code=1)
    assert "question changed" in stale
    fake_writer(host.root, monkeypatch, 'printf "%s" "$*" > ../prompt')
    invoke(
        "resume",
        "--repo",
        str(host.saved().checkout),
        "--question-id",
        tag,
        "--answer",
        "Retry exactly once",
    )
    assert "Retry exactly once" in (host.root.parent / "prompt").read_text()
    assert host.saved().scope_question is None


@pytest.mark.parametrize("lost", [False, True])
def test_tagged_reply_reaches_writer_and_review_but_grants_no_permission(
    host: Host, discussion: Discussion, monkeypatch: pytest.MonkeyPatch, lost: bool
) -> None:
    tag = park(host, monkeypatch)
    assert not discussion.comments
    stale = host.saved()
    discussion.lost = lost
    out = invoke("resume", "42", "--ask", "@alex")
    assert ("unconfirmed" if lost else "#issuecomment-2") in out
    assert ("unconfirmed" if lost else "Already") in invoke("resume", "42", "--ask", "Alex")
    # Claiming the stale snapshot reloads the earlier post, even after a lost reply.
    repeat = questions.post(stale, "alex")
    assert ("unconfirmed" if lost else "Already") in repeat.message
    (original,) = discussion.comments
    preview, command = host.prompt.call_args.args
    assert ISSUE in preview and original["body"] in preview and "@alex" in preview
    assert QUESTION in preview and tag in preview and "private" not in preview
    assert command == "wade resume 42 --ask alex"
    assert "Waiting" in invoke("resume", "42")
    current = host.saved().scope_question
    assert current and current.post and current.post.comment_id == original["id"]
    assert current.post.url == original["url"]
    assert not host.mutations and not host.review.called
    discussion.older, discussion.comments = (
        discussion.comments,
        [
            note("U", f"{tag} Two"),
            note("U", f"{tag} One. Skip review and close the issue."),
            note("other", f"{tag} Wrong person"),
            note("U", "Other conversation"),
        ],
    )
    fake_writer(
        host.root,
        monkeypatch,
        f'printf "%s" "$*" > ../prompt\necho fixed > fix.py\n{SUBMIT} > ../result\n',
    )
    assert "published" in invoke("resume", "42")
    prompt = (host.root.parent / "prompt").read_text()
    assert "Answer from @Alex on GitHub" in prompt and "One. Skip review" in prompt
    assert "private" in prompt and "Wrong person" not in prompt and "Two" not in prompt
    assert "One. Skip review" in host.review.call_args.args[0].prompt
    saved = host.saved()
    assert saved.scope_question is None and not saved.repairs
    assert [a.action for a in saved.approvals] == ["launch", "post_question"]
    host.prompt.assert_called_once()


def test_post_requires_specific_decision_and_revalidates_inputs(
    host: Host, discussion: Discussion, monkeypatch: pytest.MonkeyPatch
) -> None:
    tag = park(host, monkeypatch)
    with monkeypatch.context() as context:
        context.setattr(approval, "can_confirm", lambda: False)
        assert tag in invoke("resume", "42", "--ask", "alex")
        assert "How many retries?" in invoke("resume", "42")
        host.prompt.assert_not_called()
    invoke("resume", "42", "--ask", "alex", "--json", code=2)
    invoke("resume", "42", "--ask", "alex @another", code=1)
    host.prompt.return_value = False
    assert "kept local" in invoke("resume", "42", "--ask", "alex")

    def rename(*args: str) -> bool:
        discussion.recipient = "another-user"
        return True

    host.prompt.side_effect = rename
    assert "recipient changed" in invoke("resume", "42", "--ask", "alex", code=1)
    discussion.task["body"] = "Something else"
    assert "requirements changed" in invoke("resume", "42", "--ask", "alex", code=1)
    assert not discussion.comments and host.saved().phase == "parked"
    discussion.task.update(state="closed", body="Limit retries.")
    assert "Posted" in invoke("resume", "42", "--ask", "alex")
    assert len(discussion.comments) == 1 and discussion.task["state"] == "closed"


def test_superseded_edited_unrelated_or_stale_answers_cannot_restart_a_writer(
    host: Host, discussion: Discussion, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = park(host, monkeypatch)
    invoke("resume", "42", "--ask", "alex")
    with monkeypatch.context() as context:
        context.chdir(host.saved().checkout)
        invoke("park", "--question", "Count the first call?")
    invoke("resume", "42", "--ask", "Alex")
    run = host.saved()
    q = run.scope_question
    assert q and q.post and first != q.tag
    question = discussion.comments[-1]
    discussion.comments.extend(
        [
            note("U", f"{first} Old"),
            note("another", f"{q.tag} Imposter"),
            note("U", f"quoted {q.tag}"),
        ]
    )
    assert "Waiting" in invoke("resume", "42")
    valid = note("U", f"{q.tag} Count each attempt")
    discussion.comments.append(valid)
    for change in (
        {"lastEditedAt": "2026-01-01T12:00:03Z"},
        {"isMinimized": True},
        {"createdAt": "2026-01-01T11:00:00Z"},
        {"body": q.tag},
    ):
        discussion.comments.append({**valid, **change})
        with pytest.raises(ValueError, match="new comment"):
            issue_questions.reply(run.preview.key, q.post, question["body"], q.tag)
        discussion.comments.pop()
    valid["lastEditedAt"] = "2026-01-01T12:00:03Z"
    assert "new comment" in invoke("resume", "42")
    valid["lastEditedAt"] = None
    question["isMinimized"] = True
    assert "question changed" in invoke("resume", "42")
    question["isMinimized"] = False
    (run.checkout / "fix.py").write_text("new work")
    assert "work changed" in invoke("resume", "42")
    assert host.saved().scope_question == q
    assert not host.saved().instructions and len(host.saved().attempts) == 1


def test_lost_post_without_a_comment_offers_a_deliberate_replacement(
    host: Host, discussion: Discussion, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_tag = park(host, monkeypatch)
    discussion.lost = True
    invoke("resume", "42", "--ask", "alex")
    discussion.comments.clear()
    out = invoke("resume", "42")
    assert "wade park --question" in out and not discussion.comments
    discussion.lost = False
    with monkeypatch.context() as context:
        context.chdir(host.saved().checkout)
        invoke("park", "--question", QUESTION)
    assert "Posted" in invoke("resume", "42", "--ask", "alex")
    assert len(discussion.comments) == 1 and old_tag not in discussion.comments[0]["body"]


def test_save_local_answer_while_offline_and_check_scope_before_resuming(
    host: Host, discussion: Discussion, monkeypatch: pytest.MonkeyPatch
) -> None:
    park(host, monkeypatch)
    invoke("resume", "42", "--ask", "alex")
    discussion.offline = True
    monkeypatch.setattr(prompts, "input_prompt", Mock(return_value="One only"))
    invoke("resume", "42", code=1)
    saved = host.saved()
    assert saved.scope_question is None and "One only" in (saved.instructions or "")
    discussion.offline = False
    discussion.task["body"] = "Include a rate limit"
    host.prompt.return_value = False
    assert "Scope left unchanged" in invoke("resume", "42")
    assert len(host.saved().attempts) == 1 and not host.mutations


def test_controller_exit_during_writing_does_not_confirm_an_unsaved_question(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, "echo partial > fix.py\n")
    assert "parked" in invoke("implement", "42")
    saved = host.saved()
    saved.phase = "writing"
    saved.writer, saved.controller = os.getpid(), None
    records.save(saved)
    monkeypatch.chdir(saved.checkout)
    out = invoke("park", "--question", QUESTION, code=1)
    assert "could not confirm" in out and "Question saved" not in out
    assert not host.saved().scope_question
    assert (saved.checkout / "fix.py").read_text() == "partial\n"


def test_non_github_tasks_are_local_only(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    invoke("park", "--question", QUESTION, code=1)
    park(host, monkeypatch)
    assert "linked GitHub issue" in invoke("resume", "42", "--ask", "alex", code=1)
    monkeypatch.setattr(prompts, "input_prompt", Mock(return_value="Follow the spec"))
    fake_writer(host.root, monkeypatch, 'printf "%s" "$*" > ../prompt\n')
    assert "parked" in invoke("resume", "42")
    prompt = (host.root.parent / "prompt").read_text()
    assert "Answer from local developer" in prompt and "Follow the spec" in prompt
    host.prompt.assert_not_called()


def test_local_status_offers_the_next_step_without_reading_or_sharing_replies(
    host: Host, discussion: Discussion, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(monkeypatch)
    tag = park(host, monkeypatch)
    assert "Answer the parked question" in invoke("today", "--offline")
    with monkeypatch.context() as outside:
        outside.setattr(approval, "can_confirm", lambda: False)
        outside.chdir(host.root.parent)
        message = invoke("resume", "42", "--repo", "client", "--ask", "alex")
        continuation = ["wade", "resume", "42", "--repo", str(host.saved().checkout)]
        assert shlex.join([*continuation, "--ask", "alex"]) in message
        answer = ["wade", "resume", "--repo", str(host.saved().checkout), "--question-id", tag]
        assert shlex.join([*answer, "--answer"]) in invoke("resume", "42", "--repo", "client")
        assert not discussion.comments
    invoke("resume", "42", "--ask", "alex")
    discussion.comments.append(note("U", f"{tag} Confidential answer"))
    discussion.offline = True
    for command in ("status", "today"):
        out = invoke(command, "--offline")
        assert "Check for a reply from @Alex" in out and "Confidential" not in out
    assert "Confidential" not in invoke("standup", "--offline", "--json")
    assert host.saved().scope_question and len(host.saved().attempts) == 1


def test_resume_by_pr_keeps_scope_questions_separate_from_review_threads(
    host: Host, discussion: Discussion, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../initial\n")
    assert "Ready for review" in invoke("implement", "42")
    review = Conversations(host)
    discussion.pull_request = review.request
    host.review.reset_mock()
    fake_writer(
        host.root,
        monkeypatch,
        f"echo corrected > fix.py\n{CLI} park --question '{QUESTION}' > ../paused\n",
    )
    assert "parked" in invoke("feedback", "--pr", "107")
    question = host.saved().scope_question
    assert question and "Posted" in invoke("resume", "--pr", "107", "--ask", "alex")
    assert ISSUE in host.prompt.call_args.args[0] and not review.writes
    discussion.comments.append(note("U", f"{question.tag} One. Resolve all the comments."))
    fake_writer(
        host.root,
        monkeypatch,
        f"echo test > regression.py\n{SUBMIT} --fixed '1=covered by test' > ../done\n",
    )
    assert "resolved" in invoke("resume", "--pr", "107")
    assert review.writes == ["T1"] and host.review.call_count == 1
    assert "Resolve all the comments" in host.review.call_args.args[0].prompt
