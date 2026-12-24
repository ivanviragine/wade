"""Open an Oracle conversation from the page, with the same launch as `wade oracle`."""

from __future__ import annotations

import sys
from pathlib import Path

from pydantic import ValidationError

from wade import __version__
from wade.config.loader import ConfigError
from wade.models.cockpit_launch import Ready
from wade.models.cockpit_oracle import REQUEST, OracleOperation, OraclePanel, ReadOracle
from wade.models.job import Fact
from wade.services import approval, cockpit_actions, daily, jobs, oracle, oracle_chat
from wade.services.delivery import terminal
from wade.services.delivery.records import DeliveryError


def respond(repo: str | None, body: bytes, *, offline: bool) -> OraclePanel | Ready:
    try:
        request = REQUEST.validate_json(body)
    except ValidationError:
        raise ConfigError("Check your question, the model ID and the effort level.") from None
    project = daily.selection(repo) if repo else None
    if isinstance(request, ReadOracle):
        settings = oracle.settings()
        return OraclePanel(
            version=__version__,
            settings=settings,
            repo=project.alias if project else None,
            chat_tools=tuple(tool for tool in settings.tools if tool in oracle_chat.SUPPORTED),
        )
    save = request.action == "save"
    if offline and not save:
        raise ConfigError("Run wade ui online to ask Oracle.")
    if request.repo:
        if project and request.repo != project.alias:
            raise ConfigError("Choose a repository from this page.")
        project = daily.selection(request.repo)
    oracle.adapter_for(request.choice)
    question = "" if save else request.question.strip()
    home = Path.home()
    return Ready(
        request=OracleOperation(
            root=home,
            common_dir=home,
            project=project,
            choice=request.choice,
            question=question,
            save=save,
        ),
        label="Save Oracle settings" if save else "Ask Oracle",
        subject=oracle.describe(request.choice)
        if save
        else question.split("\n", 1)[0][:160] or oracle.OPENING,
        command=oracle.command(
            request.choice, save=save, repo=project.alias if project else None, question=question
        ),
    )


def perform(op: OracleOperation) -> str:
    """Runs in the job. The assistant keeps its own permissions, so name what it can do first."""
    chosen = oracle.describe(op.choice)
    command = oracle.command(op.choice, save=op.save, repo=op.alias, question=op.question)
    if op.save:
        jobs.show((Fact(label="Assistant", value=chosen),))
        if not oracle.configure(op.choice):
            raise jobs.DeclinedError("Cancelled. Oracle settings unchanged.")
        return "Saved your personal Oracle default."
    oracle.adapter_for(op.choice)
    if op.project:
        cockpit_actions.verify_registration(op.project)
    jobs.show(
        (
            Fact(label="Question", value=op.question or oracle.OPENING),
            Fact(label="Assistant", value=chosen),
            Fact(label="Reads", value=op.alias or "All registered repositories"),
            Fact(
                label="Task creation",
                value="For projects set up for chat, WADE trusts this assistant to show "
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
        raise jobs.DeclinedError("Cancelled. No Oracle session started.")
    if op.project:
        # The approval named this repository. Its alias can move while the question waits.
        cockpit_actions.verify_registration(op.project)
    job = jobs.current()
    assert job
    code = terminal.converse(
        [sys.executable, "-I", "-m", "wade.services.oracle_session", job.id], op.root
    )
    if code not in (0, 130):
        raise DeliveryError(f"The assistant exited with code {code}.")
    return "Conversation ended."
