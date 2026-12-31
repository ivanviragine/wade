"""A parked writer can ask for context. A reply never authorizes an operation."""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterator
from contextlib import contextmanager

from wade.git import candidate
from wade.models.config import ProviderID
from wade.models.run import Authorization, Reply, Run, ScopeQuestion
from wade.providers import issue_questions as github
from wade.services import approval, requirements
from wade.services.delivery import gates, preparation, records
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS, resolve_target
from wade.ui import prompts
from wade.utils.templates import load_prompt_template


def remember(run: Run, text: str, fingerprint: str) -> None:
    run.scope_question = ScopeQuestion(
        text=text.strip(), scope=requirements.agreement(run.preview), fingerprint=fingerprint
    )
    run.next_action = text.strip()


def _idle(run: Run) -> bool:
    """A parked writer without another decision to make first."""
    return (
        run.phase == "parked"
        and not run.retry_closing
        and not (run.reply and run.reply.question)
        and any(a.stage == "writer" for a in run.attempts)
    )


@contextmanager
def _parked(run: Run) -> Iterator[None]:
    """Reuse the controller claim during a local edit, prompt or provider call."""
    if not _idle(run) or records.claim(run, resume=True) is not run:
        raise DeliveryError("Wait for the writer to park or handle the outstanding decision.")
    try:
        yield
    finally:
        run.controller = None
        records.save(run)


def replace(run: Run, text: str) -> None:
    with _parked(run):
        remember(run, text, candidate.fingerprint(run))


def _body(question: ScopeQuestion, login: str) -> str:
    quoted = "\n".join("    " + line for line in question.text.splitlines())
    return (
        f"@{login.lower()}, could you clarify this task?\n\n{quoted}\n\n"
        f"Start a new comment with `{question.tag}` followed by a space and your answer. "
        "Your reply supplies context only. It cannot grant permissions."
    )


def _current(run: Run, question: ScopeQuestion) -> None:
    target = resolve_target(
        run.root, explicit=run.preview.target.base, external=run.preview.target.external
    )
    preparation.check_scope(run, target)
    if (
        requirements.agreement(run.preview) != question.scope
        or candidate.fingerprint(run) != question.fingerprint
    ):
        raise DeliveryError("The work changed. Ask a new question or answer locally.")


def _on_github(run: Run) -> bool:
    key = run.preview.key
    return key.provider == ProviderID.GITHUB and key.scope == run.repository


def postable(run: Run) -> bool:
    """Whether a parked question still waits on this computer and could go to its issue."""
    asked = run.scope_question
    return asked is not None and not asked.post and _idle(run) and _on_github(run)


def post(run: Run, recipient: str) -> Reply:
    login = recipient.removeprefix("@")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", login):
        raise DeliveryError("Name one GitHub user with --ask LOGIN.")
    with _parked(run):
        key = run.preview.key
        if not _on_github(run):
            raise DeliveryError(
                "Only the linked GitHub issue can receive a question. Answer locally."
            )
        question = run.scope_question
        if not question:
            raise DeliveryError("Park the writer with wade park --question first.")
        resume = preparation.resume_command(run)
        if question.post:
            state = "Already requested" if question.post.comment_id else "Post unconfirmed"
            return Reply(
                kind="parked",
                message=f"{state} for @{question.post.login}. Check with {resume}.",
            )
        continuation = f"{resume} --ask {login}"
        body = _body(question, login)
        preview = f"Post this comment to https://{key.scope}/issues/{key.task_id}?\n\n{body}"
        if not approval.can_confirm():
            return Reply(kind="parked", message=approval.pending(preview, continuation))
        _current(run, question)
        target = github.address(key, login)
        if not approval.confirm_action(preview, continuation):
            return Reply(kind="parked", message="Question kept local.")
        _current(run, question)
        if github.address(key, login) != target:
            raise DeliveryError(
                "The issue, account or recipient changed. Review the question again."
            )
        run.approvals.append(
            Authorization(
                action="post_question", evidence=gates.digest(target, body), description=preview
            )
        )
        # Record the exact post intent before the only write. A lost response is
        # recovered by reading this same issue on resume, never by reposting.
        run.scope_question = question.model_copy(update={"post": target})
        records.save(run)
        try:
            sent = github.send(key, target, body)
        except SETUP_ERRORS:
            return Reply(
                kind="parked", message=f"Post unconfirmed. Check with {resume} before asking again."
            )
        run.scope_question = question.model_copy(update={"post": sent})
        run.next_action = f"Waiting for @{sent.login} · {question.text}"
        return Reply(kind="parked", message=f"Posted {sent.url}. Check for a reply with {resume}.")


def answer(run: Run) -> Reply | None:
    """Collect a clarification before normal resume checks. Local input needs no tracker."""
    question = run.scope_question
    if not question:
        return None
    text = None
    source = "local developer"
    prompts.note(question.text)
    if remote := question.post:
        try:
            confirmed, text = github.reply(
                run.preview.key, remote, _body(question, remote.login), question.tag
            )
            if confirmed != remote:
                run.scope_question = question.model_copy(update={"post": confirmed})
                run.next_action = f"Waiting for @{confirmed.login} · {question.text}"
                records.save(run)
            if text:
                _current(run, question)
                source = f"@{remote.login} on GitHub"
                prompts.note(f"{source} · {text}")
            else:
                prompts.note(f"Waiting for @{remote.login}.")
        except SETUP_ERRORS as exc:
            text = None
            prompts.note(f"Cannot verify a current reply. {exc}")
    if not text and not approval.can_confirm():
        command = shlex.join(
            ["wade", "resume", "--repo", str(run.checkout), "--question-id", question.tag]
        )
        return Reply(kind="parked", message=f'{question.text} Answer with {command} --answer "..."')
    if not text:
        text = prompts.input_prompt("Answer here or leave blank to stay parked", allow_empty=True)
    if not text.strip():
        return Reply(kind="parked", message=f"Question saved. {preparation.resume_command(run)}")
    _record_answer(run, source, text)
    return None


def answer_locally(run: Run, text: str, tag: str | None) -> None:
    """Record the user's answer in the same parked checkout as the terminal prompt."""
    question = run.scope_question
    if not question or not text.strip():
        raise DeliveryError("Supply an answer to a parked question.")
    with _parked(run):
        if run.scope_question != question or (tag is not None and tag != question.tag):
            raise DeliveryError("The question changed. Read it before answering.")
        _record_answer(run, "local developer", text)


def _record_answer(run: Run, source: str, text: str) -> None:
    question = run.scope_question
    assert question
    context = load_prompt_template("scope-answer.md").format(
        question=question.text, source=source, answer=text.strip()
    )
    run.instructions = "\n\n".join(item for item in (run.instructions, context) if item)
    run.scope_question = None
    run.next_action = run.submission.explanation if run.submission and run.submission.park else None
    records.save(run)
