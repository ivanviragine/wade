"""A parked writer can ask for context. A reply never authorizes an operation."""

from __future__ import annotations

import re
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
from wade.ui.console import literal
from wade.utils.templates import load_prompt_template


def remember(run: Run, text: str, fingerprint: str) -> None:
    run.scope_question = ScopeQuestion(
        text=text.strip(), scope=requirements.agreement(run.preview), fingerprint=fingerprint
    )
    run.next_action = text.strip()


@contextmanager
def _parked(run: Run) -> Iterator[None]:
    """Reuse the controller claim during a local edit, prompt or provider call."""
    if (
        run.phase != "parked"
        or run.retry_closing
        or (run.reply and run.reply.question)
        or not any(a.stage == "writer" for a in run.attempts)
        or records.claim(run, resume=True) is not run
    ):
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
    target = resolve_target(run.root, explicit=run.preview.target.base)
    preparation.check_scope(run, target)
    if (
        requirements.agreement(run.preview) != question.scope
        or candidate.fingerprint(run) != question.fingerprint
    ):
        raise DeliveryError("The work changed. Ask a new question or answer locally.")


def post(run: Run, recipient: str) -> Reply:
    key = run.preview.key
    if key.provider != ProviderID.GITHUB or key.scope != run.repository:
        raise DeliveryError("Only the linked GitHub issue can receive a question. Answer locally.")
    login = recipient.removeprefix("@")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", login):
        raise DeliveryError("Name one GitHub user with --ask LOGIN.")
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
        return Reply(
            kind="parked", message=f"{preview}\nConfirm in a terminal with {continuation}."
        )
    with _parked(run):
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
    if not approval.can_confirm():
        return Reply(kind="parked", message=f"{question.text} Answer in a separate terminal.")
    text = None
    source = "local developer"
    print(literal(question.text))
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
                print(literal(f"{source} · {text}"))
            else:
                print(f"Waiting for @{literal(remote.login)}.")
        except SETUP_ERRORS as exc:
            text = None
            print(literal(f"Cannot verify a current reply. {exc}"))
    if not text:
        text = prompts.input_prompt("Answer here or leave blank to stay parked", allow_empty=True)
    if not text.strip():
        return Reply(kind="parked", message=f"Question saved. {preparation.resume_command(run)}")
    context = load_prompt_template("scope-answer.md").format(
        question=question.text, source=source, answer=text.strip()
    )
    run.instructions = "\n\n".join(item for item in (run.instructions, context) if item)
    run.scope_question = None
    run.next_action = run.submission.explanation if run.submission and run.submission.park else None
    records.save(run)
    return None
