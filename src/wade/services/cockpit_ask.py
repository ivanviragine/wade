"""Open a conversation from the page, with the same launch as `wade ask`."""

from __future__ import annotations

import sys
from pathlib import Path

from pydantic import ValidationError

from wade import __version__
from wade.config.loader import ConfigError
from wade.models.cockpit_ask import REQUEST, AskedProject, AskOperation, AskPanel, ReadAsk
from wade.models.cockpit_launch import Ready
from wade.models.job import Fact
from wade.models.repo_groups import Scope
from wade.services import approval, ask, ask_chat, cockpit_actions, jobs, personal, repo_groups
from wade.services.delivery import terminal
from wade.services.delivery.records import DeliveryError


def respond(repo: str | None, body: bytes, *, offline: bool) -> AskPanel | Ready:
    try:
        request = REQUEST.validate_json(body)
    except ValidationError:
        raise ConfigError("Check your question, the model ID and the effort level.") from None
    project = personal.selection(repo) if repo else None
    if isinstance(request, ReadAsk):
        settings = ask.settings()
        return AskPanel(
            version=__version__,
            settings=settings,
            repo=project.alias if project else None,
            chat_tools=tuple(tool for tool in settings.tools if tool in ask_chat.SUPPORTED),
        )
    save = request.action == "save"
    if offline and not save:
        raise ConfigError("Run wade ui online to ask a question.")
    if project and (request.group or request.repo not in (None, project.alias)):
        raise ConfigError("Choose a repository from this page.")
    scope = Scope(repo=project.alias if project else request.repo, project=request.group)
    group = None
    registered = None
    reference = repo if repo and repo_groups.is_repository_reference(repo) and not save else None
    if request.repo:
        project = personal.selection(request.repo)
        if not save and request.mark != repo_groups.mark([project]):
            raise ConfigError(
                f"{project.alias} is another repository now. Refresh, then ask again."
            )
    elif request.group:
        # Also in the command for a separate terminal.
        scope = fixed = Scope(project=repo_groups.bound(request.group))
        group = AskedProject(
            key=fixed.project or "",
            name=ask.name_of(fixed),
            folders=tuple(p.common_dir for p in repo_groups.covered(fixed)),
        )
    if project and not save:
        scope = Scope(repo=reference) if reference else repo_groups.bound_repository(project)
    elif not group and not save:
        registered = request.mark or ""
        ask.verify_registry(registered)
    ask.adapter_for(request.choice)
    question = "" if save else request.question.strip()
    home = Path.home()
    return Ready(
        request=AskOperation(
            root=home,
            common_dir=home,
            project=project,
            repository=reference,
            group=group,
            registered=registered,
            choice=request.choice,
            question=question,
            save=save,
        ),
        label="Save default assistant" if save else "Ask WADE",
        subject=ask.describe(request.choice)
        if save
        else question.split("\n", 1)[0][:160] or ask.OPENING,
        command=ask.command(
            request.choice,
            save=save,
            scope=ask.named(scope),
            question=question,
            registered=registered,
        ),
    )


def verify(op: AskOperation) -> None:
    """Confirm the repositories still match the conversation being started."""
    if op.save:
        return
    repo_groups.covered(op.scope)
    ask.verify_registry(op.registered)
    if op.project:
        cockpit_actions.verify_registration(op.project)


def perform(op: AskOperation) -> str:
    """Runs in the job. The assistant keeps its own permissions, so name what it can do first."""
    chosen = ask.describe(op.choice)
    scope = (
        repo_groups.bound_repository(op.project)
        if op.project and not op.repository
        else ask.named(op.scope)
    )
    command = ask.command(
        op.choice, save=op.save, scope=scope, question=op.question, registered=op.registered
    )
    if op.save:
        jobs.show((Fact(label="Assistant", value=chosen),))
        if not ask.configure(op.choice):
            raise jobs.DeclinedError("Cancelled. Your default assistant is unchanged.")
        return "Saved your default assistant."
    ask.adapter_for(op.choice)
    verify(op)
    jobs.show(
        (
            Fact(label="Question", value=op.question or ask.OPENING),
            Fact(label="Assistant", value=chosen),
            Fact(label="Reads", value=ask.name_of(scope)),
            Fact(
                label="Task creation",
                value="For repositories set up for chat, WADE trusts this assistant to show "
                "the draft and ask for your approval before creating it.",
            ),
            Fact(
                label="Access",
                value="The assistant keeps its own permissions. "
                "It can send your question and what it reads to its provider.",
            ),
        )
    )
    if not approval.confirm_action(f"Start a conversation with {chosen}?", command):
        raise jobs.DeclinedError("Cancelled. No conversation started.")
    verify(op)
    job = jobs.current()
    assert job
    code = terminal.converse(
        [sys.executable, "-I", "-m", "wade.services.ask_session", job.id], op.root
    )
    if code not in (0, 130):
        raise DeliveryError(f"The assistant exited with code {code}.")
    return "Conversation ended."
