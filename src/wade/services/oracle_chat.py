"""Read-only Oracle turns. The browser owns the transcript and any editable draft."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from crossby import api
from crossby.models.ai import AIToolID
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.models.activity import Registration
from wade.models.cockpit import Outcome
from wade.models.oracle import OracleChoice
from wade.models.oracle_chat import REQUEST, Draft, Lookup, Reference, Reply, Response, Stop, Turn
from wade.models.run import Attempt
from wade.services import cockpit_actions, cockpit_targets, daily, oracle, personal, project_tasks
from wade.services.delivery import runtime
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS
from wade.utils.templates import load_prompt_template

SUPPORTED = (AIToolID.CLAUDE, AIToolID.CODEX)


def _ask(choice: OracleChoice, prompt: str, cancel: threading.Event) -> Response:
    """One fresh read-only call. Only a final, validated response can become a draft."""
    if cancel.is_set():
        raise ConfigError("Stopped.")
    with TemporaryDirectory(prefix="wade-oracle-") as folder:
        request = runtime.request(choice, Path(folder), prompt, schema=Response)
        request = request.model_copy(update={"timeout_seconds": 180.0})
        attempt = Attempt(stage="oracle_chat", participant=choice, material="")
        try:
            return runtime.collect(attempt, Response, lambda: api.ask(request, cancel=cancel))
        except DeliveryError:
            if cancel.is_set():
                raise ConfigError("Stopped.") from None
            raise ConfigError(
                f"{choice.tool} could not answer ({attempt.outcome.replace('_', ' ')}). "
                "Check the assistant, model and sign-in, or open the terminal."
            ) from None
        finally:
            attempt.finished = datetime.now(UTC)
            root = Path.home() / ".wade" / "oracle"
            runtime.record_usage(root, root, attempt)


def _lookup(query: Lookup, projects: dict[str, Registration], *, on_tasks: bool) -> str:
    """Use the same tracker as the page, even when Tasks and Today have different sources."""
    if query.project not in projects or (query.task is not None and not 0 < len(query.task) <= 200):
        return "Outside the available scope."
    try:
        project = projects[query.project]
        cockpit_actions.verify_registration(project)
        with project_tasks.access(
            project.root,
            repo=None if on_tasks else project.alias,
            extra=personal.exclusions(project) if on_tasks else None,
        ) as source:
            if (source.root, source.checkout.common_dir) != (project.root, project.common_dir):
                return "The registered checkout changed."
            if query.task is not None:
                task = project_tasks.read(source, query.task)
                return json.dumps(
                    {
                        "id": task.id,
                        "title": task.title[:300],
                        "state": task.state,
                        "body": task.body[:10000],
                        "truncated": len(task.body) > 10000,
                    },
                    ensure_ascii=False,
                )
            rows = project_tasks.tasks(source, "open", 51)
            return json.dumps(
                {
                    "open": [(item.id, item.title[:300]) for item in rows[:50]],
                    "truncated": len(rows) > 50,
                },
                ensure_ascii=False,
            )
    except SETUP_ERRORS:
        return "This work is unavailable or excluded."


def answer(repo: str | None, turn: Turn, cancel: threading.Event) -> Reply:
    if turn.choice.tool not in SUPPORTED:
        raise ConfigError("Choose Claude Code or Codex for chat.")
    if not turn.question.strip():
        raise ConfigError("Enter a question.")
    oracle.adapter_for(turn.choice)
    fixed = daily.selection(repo).alias if repo else None
    if fixed and turn.repo and fixed != turn.repo:
        raise ConfigError("Use this page's repository.")
    scope = fixed or turn.repo
    projects = {item.alias: item for item in cockpit_targets.places(scope)}
    if turn.page.project and turn.page.project not in projects:
        raise ConfigError("This page belongs to another project. Check the scope.")
    # Reapply local exclusions. Reuse the tracker's cache from Today for ordinary turns.
    view = daily.collect(scope, offline=True)
    summary = oracle.summarize(view)
    facts = turn.model_dump(mode="json", include={"question", "history", "page", "draft"})
    facts["projects"] = sorted(projects)
    facts["today"] = summary.model_dump(mode="json", exclude_none=True)
    prompt = load_prompt_template("oracle-chat.md") + "\n" + json.dumps(facts, ensure_ascii=False)
    response = _ask(turn.choice, prompt, cancel)
    if response.lookup and not cancel.is_set():
        on_tasks = turn.page.project_tracker and response.lookup.project == turn.page.project
        prompt += "\nProject tracker lookup " if on_tasks else "\nPersonal tracker lookup "
        prompt += response.lookup.model_dump_json()
        prompt += "\nResult " + _lookup(response.lookup, projects, on_tasks=on_tasks)
        response = _ask(turn.choice, prompt, cancel)
    if cancel.is_set():
        raise ConfigError("Stopped.")
    if not response.answer.strip() or len(response.answer) > 16000 or response.lookup:
        raise ConfigError("Oracle returned an incomplete answer. Try a more specific question.")
    draft = None
    if item := response.draft:
        try:
            draft = Draft(
                project=item.project
                if item.project in projects or item.project == "@wade"
                else None,
                title=item.title.strip(),
                body=item.body,
                labels=item.labels,
            )
        except ValidationError:
            raise ConfigError("Oracle returned an invalid draft. Ask for a shorter task.") from None
        if not project_tasks.one_line(draft.title) or any(
            not project_tasks.one_line(label) for label in draft.labels
        ):
            raise ConfigError("Ask Oracle for a single-line title and labels.")
    refs = []
    for index in dict.fromkeys(response.references):
        if 0 <= index < len(summary.candidates):
            action = view.attention[index]
            if action.work_index is not None:
                refs.append(
                    Reference(
                        project=action.project,
                        subject=action.subject,
                        work=cockpit_actions.address(view.work[action.work_index]),
                    )
                )
    return Reply(answer=response.answer.strip(), draft=draft, references=tuple(refs))


class Chat:
    """A slow answer never owns the dashboard lock. A stale Stop cannot cancel a later turn."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: tuple[str, threading.Event] | None = None

    def stop(self, identifier: str | None = None) -> None:
        with self._lock:
            if self._current and identifier in (None, self._current[0]):
                self._current[1].set()

    def respond(self, repo: str | None, body: bytes) -> Reply | Outcome:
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
                raise ConfigError(
                    "Oracle is still answering. Wait for it or stop the current reply."
                )
            self._current = (turn.id, cancel)
        try:
            return answer(repo, turn, cancel)
        finally:
            with self._lock:
                self._current = None
