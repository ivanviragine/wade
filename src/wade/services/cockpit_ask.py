"""Open a conversation from the page, with the same launch as `wade ask`."""

from __future__ import annotations

import sys
from pathlib import Path

from pydantic import ValidationError

from wade import __version__
from wade.config.loader import ConfigError
from wade.models.cockpit_ask import (
    REQUEST,
    AskedProject,
    AskOperation,
    AskPanel,
    Navigate,
    PageContext,
    ReadAsk,
)
from wade.models.cockpit_launch import Ready
from wade.models.job import Fact
from wade.models.repo_groups import Scope
from wade.services import ask, ask_chat, cockpit_actions, jobs, personal, repo_groups
from wade.services.delivery import terminal
from wade.services.delivery.records import DeliveryError


def respond(
    repo: str | None, body: bytes, *, offline: bool
) -> AskPanel | Ready | Navigate | PageContext:
    try:
        request = REQUEST.validate_json(body)
    except ValidationError:
        raise ConfigError("Check your question, the model ID and the effort level.") from None
    project = personal.selection(repo) if repo else None
    if isinstance(request, Navigate):
        job = jobs.load(Path.home(), request.job)
        if (
            not isinstance(job.request, AskOperation)
            or job.request.save
            or (project and job.request.project != project)
        ):
            raise ConfigError("This is not the current conversation.")
        ask.update_page(job.id, request.context)
        return request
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
    if request.checkout and not (project or group):
        raise ConfigError("Select the repository for this worktree.")
    checkout = ask.folder(scope, request.checkout) if not save and (project or group) else None
    if request.action == "context":
        target = scope if scope.repo or scope.project else None
        return PageContext(pointers=ask.context(ask.folder(target, checkout), target))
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
            checkout=checkout,
            context=request.context,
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
            checkout=request.checkout,
            pointers=request.context,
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
            Fact(label="Folder", value=str(ask.folder(scope, op.checkout))),
            Fact(
                label="Access",
                value="The assistant keeps its own permissions. "
                "It can send your question and what it reads to its provider.",
            ),
        )
    )
    job = jobs.current()
    assert job
    root = ask.folder(scope, op.checkout)
    if not scope:
        root.mkdir(parents=True, exist_ok=True)
    ask.update_page(
        job.id, op.context if op.context is not None else ask.context(root, scope), initial=True
    )
    code = terminal.converse(
        [sys.executable, "-I", "-m", "wade.services.ask_session", job.id], root
    )
    if code not in (0, 130):
        raise DeliveryError(f"The assistant exited with code {code}.")
    return "Conversation ended."
