"""Structured setup advice and shared calls for Heads Up and comment suggestions."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, TypeVar

from crossby import api
from crossby.models.ai import AIToolID
from pydantic import BaseModel, ValidationError

from wade.config.loader import ConfigError
from wade.git.checkout import is_github_repository, origin_repository
from wade.models.ask import AskChoice
from wade.models.ask_chat import REQUEST, Busy, SetupReply, SetupTurn, Stop
from wade.models.cockpit import Outcome
from wade.models.defaults import CREDENTIAL
from wade.models.run import Attempt
from wade.services import ask, cockpit_settings, personal_skills, preferences
from wade.services.delivery import runtime
from wade.services.delivery.records import DeliveryError
from wade.utils.templates import load_prompt_template

SUPPORTED = (AIToolID.CLAUDE, AIToolID.CODEX)
_Reply = TypeVar("_Reply", bound=BaseModel)


def consult(
    choice: AskChoice,
    prompt: str,
    schema: type[_Reply],
    cancel: threading.Event,
    stage: Literal["ask_chat", "heads_up", "comments"] = "ask_chat",
    *,
    deadline: float | None = None,
    project: Path | None = None,
    readable_dirs: tuple[Path, ...] = (),
    inspection_range: str | None = None,
    timeout_seconds: float = 180,
) -> _Reply:
    """One fresh read-only call. Only a final, validated response comes back."""
    if cancel.is_set():
        raise ConfigError("Stopped.")
    with TemporaryDirectory(prefix="wade-ask-") as folder:
        timeout = (
            timeout_seconds
            if deadline is None
            else min(timeout_seconds, deadline - time.monotonic())
        )
        if timeout <= 0:
            raise ConfigError("The requested deadline has passed.")
        request = runtime.request(
            choice,
            project or Path(folder),
            prompt,
            schema=schema,
            readable_dirs=readable_dirs,
            inspection_range=inspection_range,
            inspect=project is not None,
            timeout_seconds=timeout,
        )
        if project:
            runtime.check_review(request)
        attempt = Attempt(stage=stage, participant=choice, material="")
        try:
            return runtime.collect(attempt, schema, lambda: api.ask(request, cancel=cancel))
        except DeliveryError:
            if cancel.is_set():
                raise ConfigError("Stopped.") from None
            raise ConfigError(
                f"{choice.tool} could not answer ({attempt.outcome.replace('_', ' ')}). "
                "Check the assistant, model and sign-in, or open the terminal."
            ) from None
        finally:
            attempt.finished = datetime.now(UTC)
            root = project or Path.home() / ".wade" / "ask"
            runtime.record_usage(root, root, attempt)


def _setup(repo: str | None, turn: SetupTurn, cancel: threading.Event) -> SetupReply:
    if turn.choice.tool not in SUPPORTED:
        raise ConfigError("Choose Claude or Codex for setup chat.")
    if CREDENTIAL.search(turn.model_dump_json()):
        raise ConfigError(
            "Keep tokens out of messages. Use the private ClickUp field or gh auth login."
        )

    def verify() -> Path:
        for item in cockpit_settings.projects(repo).projects:
            if (
                item.key == turn.project
                and item.mark == turn.mark
                and (item.root, item.common) == cockpit_settings.opened()
            ):
                cockpit_settings.verify(item.root, item.common)
                if preferences.missing_revision(item.root) == turn.revision:
                    return item.root
        raise ConfigError("Setup changed. Refresh Today to check this repository again.")

    root = verify()
    ask.adapter_for(turn.choice)
    context = turn.model_dump(
        mode="json", exclude={"action", "id", "choice", "project", "mark", "revision"}
    )
    context["github_origin"] = is_github_repository(origin_repository(root))
    context["issues_file"] = (root / "ISSUES.md").is_file()
    prompt = load_prompt_template("setup-chat.md").format(
        tool=turn.choice.tool,
        skill=personal_skills.browser_setup_skill(),
        context=json.dumps(context),
    )
    reply = consult(turn.choice, prompt, SetupReply, cancel)
    verify()
    if cancel.is_set():
        raise ConfigError("Stopped.")
    if not 0 < len(reply.answer.strip()) <= 16000 or CREDENTIAL.search(reply.answer):
        raise ConfigError("WADE could not display this answer. Try a shorter question.")
    return reply


class Chat:
    """A slow answer never owns the dashboard lock. A stale Stop cannot cancel a later turn."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: tuple[str, threading.Event] | None = None

    def stop(self, identifier: str | None = None) -> None:
        with self._lock:
            if self._current and identifier in (None, self._current[0]):
                self._current[1].set()

    def respond(self, repo: str | None, body: bytes) -> SetupReply | Busy | Outcome:
        try:
            turn = REQUEST.validate_json(body)
        except ValidationError:
            raise ConfigError("Check the message, draft and selected assistant.") from None
        if isinstance(turn, Stop):
            self.stop(turn.id)
            return Outcome(message="Stop requested.")
        cancel = threading.Event()
        with self._lock:
            if self._current:
                return Busy(busy=self._current[0])
            self._current = (turn.id, cancel)
        try:
            return _setup(repo, turn, cancel)
        finally:
            with self._lock:
                self._current = None
