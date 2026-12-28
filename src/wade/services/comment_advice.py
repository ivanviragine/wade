"""Sort open review comments into what to fix and what to answer. The developer decides."""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from contextlib import suppress
from typing import NamedTuple

from crossby.ai_tools import account_usage
from crossby.models.ai import AIToolID
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.git import patches as git_patches
from wade.models.activity import Exclusions, Registration
from wade.models.cockpit import Findings, GuideRequest, Outcome, Overview
from wade.models.comment_advice import (
    REQUEST,
    Opinion,
    Opinions,
    PostReply,
    Suggestion,
)
from wade.models.run import FeedbackItem
from wade.providers import delivery as github
from wade.services import ask_chat, cockpit, heads_up, personal, project_tasks
from wade.utils.templates import load_prompt_template

_MOST = 20  # Conversations in one call. The next click reads the rest.
_LONGEST = 8_000  # Characters of one conversation. A part could miss the point.
_AROUND = 30  # Lines of code before and after the commented one.
_WIDTH = 300
_KEPT = 20  # Deliveries.


class _Known(NamedTuple):
    head: str
    rules: Exclusions
    found: tuple[Suggestion, ...]


def _code(project: Registration, head: str, item: FeedbackItem) -> str | None:
    """The commented lines at the commit on GitHub, with their numbers."""
    if item.source != "github" or not item.line:
        return None
    lines = git_patches.lines(project.root, head, item.paths[0])
    first = max(0, item.line - 1 - _AROUND)
    shown = lines[first : item.line + _AROUND]
    return "\n".join(f"{n} {text[:_WIDTH]}" for n, text in enumerate(shown, first + 1)) or None


def _kept_here(item: FeedbackItem, rules: Exclusions) -> str:
    """Why this conversation does not go to an assistant."""
    if any(not personal.included(path, rules) for path in item.paths) or personal.names_excluded(
        item.text, rules
    ):
        return "WADE did not send this one. It is about an excluded file."
    if item.answered:
        return "You answered last. It is the reviewer's turn."
    if len(item.text) > _LONGEST:
        return "WADE did not send this one. It is too long to read in one go."
    return ""


def _checked(answer: Opinions, sent: Sequence[FeedbackItem], tool: AIToolID) -> list[Suggestion]:
    """One usable opinion for each conversation, or none at all."""

    def usable(opinion: Opinion) -> bool:
        lines = opinion.text.strip().expandtabs(4).split("\n")
        return (
            0 < len(opinion.why.strip()) <= 600
            and project_tasks.one_line(" ".join(opinion.why.split()))
            and len(opinion.text) <= 4000
            and all(project_tasks.one_line(line) for line in lines if line)
            and bool(opinion.text.strip()) == (opinion.verdict != "decide")
        )

    opinions = sorted(answer.comments, key=lambda opinion: opinion.number)
    numbers = [opinion.number for opinion in opinions]
    if numbers != list(range(1, len(sent) + 1)) or not all(map(usable, opinions)):
        raise ConfigError("The assistant's answer was incomplete, so WADE dropped it. Try again.")
    found = []
    for item, opinion in zip(sent, opinions, strict=True):
        # WADE's own review has no conversation to answer.
        mute = item.source == "report" and opinion.verdict == "push_back"
        found.append(
            Suggestion(
                id=item.id,
                revision=item.revision,
                verdict="decide" if mute else opinion.verdict,
                why=" ".join(opinion.why.split()),
                text="" if mute else opinion.text.strip(),
                by=tool,
            )
        )
    return found


class Desk:
    """Belongs to one page server. Suggestions stay in its memory and are never saved."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._busy = threading.Lock()
        self._posting = threading.Lock()
        self._cancel = threading.Event()
        self._known: dict[str, _Known] = {}

    def stop(self) -> None:
        self._cancel.set()

    def respond(self, view: Overview | None, body: bytes) -> Findings | Outcome:
        try:
            request = REQUEST.validate_json(body)
        except ValidationError:
            raise ConfigError("Write a reply of up to 8,000 characters.") from None
        if view is None:
            raise ConfigError("Refresh this work first.")
        if isinstance(request, PostReply):
            with self._posting:  # A second click then finds the first reply.
                return _post(view, request)
        selected = GuideRequest(project=request.project, run=request.run)
        if not self._busy.acquire(blocking=False):
            raise ConfigError("Your assistant is still reading other comments. Try again soon.")
        try:
            self._suggest(view, selected)
        finally:
            self._busy.release()
        return self.findings(view, selected)

    def findings(self, view: Overview, selected: GuideRequest) -> Findings:
        """The open comments as GitHub has them now, with what still fits them."""
        project, run, pr = cockpit.open_pr(view, selected)
        found = cockpit.findings_on(project, run, pr)
        known = self._fitting(selected.run, found, personal.exclusions(project))
        choice, _ = heads_up.assistant()
        name = account_usage.usage_tool_name(choice.tool) if choice else ""
        return found.model_copy(update={"suggestions": known, "assistant": name})

    def _fitting(self, run: str, found: Findings, rules: Exclusions) -> tuple[Suggestion, ...]:
        with self._lock:
            known = self._known.get(run)
        if not known or (known.head, known.rules) != (found.head, rules):
            return ()
        now = {(item.id, item.revision) for item in found.items}
        return tuple(item for item in known.found if (item.id, item.revision) in now)

    def _suggest(self, view: Overview, selected: GuideRequest) -> None:
        choice, problem = heads_up.assistant()
        if not choice:
            raise ConfigError(problem)
        project, run, pr = cockpit.open_pr(view, selected)
        found, rules = cockpit.findings_on(project, run, pr), personal.exclusions(project)
        before = self._fitting(selected.run, found, rules)
        done = {item.id for item in before if item.by}
        sent: list[FeedbackItem] = []
        here: list[Suggestion] = []
        for item in found.items:
            if item.id in done:
                continue
            why = _kept_here(item, rules)
            if not why and len(sent) == _MOST:
                why = "Not read yet. Ask again for the rest."
            if why:
                here.append(
                    Suggestion(id=item.id, revision=item.revision, verdict="decide", why=why)
                )
            else:
                sent.append(item)
        opinions: list[Suggestion] = []
        if sent:
            facts = {
                "pr": {"number": pr.key.number, "base": pr.base, "about": run.preview.task.title},
                "comments": [
                    {
                        "number": number,
                        "from": "WADE's own review" if item.source == "report" else "GitHub",
                        "paths": item.paths,
                        "line": item.line,
                        "outdated": item.outdated,
                        "conversation": item.text,
                        "code": _code(project, found.head, item),
                    }
                    for number, item in enumerate(sent, 1)
                ],
            }
            prompt = load_prompt_template("comment-advice.md") + "\n"
            prompt += json.dumps(facts, ensure_ascii=False)
            answer = ask_chat.consult(choice, prompt, Opinions, self._cancel, stage="comments")
            opinions = _checked(answer, sent, choice.tool)
        kept = tuple(item for item in before if item.by)
        with self._lock:
            self._known.pop(selected.run, None)
            self._known[selected.run] = _Known(found.head, rules, (*kept, *opinions, *here))
            while len(self._known) > _KEPT:
                del self._known[next(iter(self._known))]


def _plain(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").strip().split("\n"))


def _post(view: Overview, wanted: PostReply) -> Outcome:
    """Once, and only below the conversation that the developer read."""
    text = _plain(wanted.text)
    if not text or not all(
        project_tasks.one_line(line.expandtabs(4)) for line in text.split("\n") if line
    ):
        raise ConfigError("Write a reply without control characters.")
    _, _, pr = cockpit.open_pr(view, GuideRequest(project=wanted.project, run=wanted.run))
    if pr.head != wanted.head:
        raise ConfigError("This PR has a new commit. Read its comments again before you answer.")
    before = github.thread(pr, wanted.id)
    if before.revision != wanted.revision:
        raise ConfigError("Someone answered meanwhile. Read the new reply first.")
    with suppress(ValueError):  # A lost response still needs a look at the thread.
        github.reply(pr, wanted.id, text)
    try:
        now = github.thread(pr, wanted.id)
    except ValueError:
        now = None
    news = now and now.answered and now.revision != wanted.revision
    if not now or not news or not _plain(now.text).endswith(text):
        raise ConfigError(
            "GitHub did not confirm the reply. Open the thread before you send it again."
        )
    # Our own reply, after its author, has to be all that is new.
    if _plain(now.text.removeprefix(before.text)).partition(": ")[2] != text:
        return Outcome(
            message="Posted, but someone answered just before you. The thread stays open. Read it."
        )
    if not wanted.resolve:
        return Outcome(message="Posted. The thread stays open.")
    with suppress(ValueError):  # The thread itself says whether this worked.
        github.resolve_thread(pr, wanted.id)
    try:
        after = github.thread(pr, wanted.id)
    except ValueError:
        return Outcome(message="Posted, but GitHub did not confirm that the thread is resolved.")
    if after.revision != now.revision:
        # A resolved thread leaves the page, and with it the answer that nobody read.
        return Outcome(
            message="Posted, but someone answered at the same moment. Read the thread on GitHub"
            + (", because it is resolved now." if after.resolved else ".")
        )
    if after.resolved:
        return Outcome(message="Posted, and the thread is resolved.")
    return Outcome(message="Posted, but GitHub did not resolve the thread.")
