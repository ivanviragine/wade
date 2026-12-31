"""Sort open review comments into what to fix and what to answer. The developer decides."""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple
from urllib.parse import quote

from crossby.ai_tools import account_usage
from crossby.models.ai import AIToolID
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.git.delivery import committed_file
from wade.git.repo import GitError
from wade.models.activity import Exclusions, Registration
from wade.models.cockpit import CodeExcerpt, Findings, GuideRequest, Outcome, Overview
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

_MOST = 20  # Conversations per batch.
_AROUND = 30  # Lines of code before and after the commented one.
_WIDTH = 300
_KEPT = 20  # Deliveries.


class _Known(NamedTuple):
    head: str
    rules: Exclusions
    found: tuple[Suggestion, ...]


def _context(
    project: Registration, head: str, item: FeedbackItem, folder: Path, number: int
) -> dict[str, object]:
    conversation = folder / f"thread-{number}.txt"
    conversation.write_text(item.text, encoding="utf-8")
    files = {}
    code = None
    for i, path in enumerate(item.paths):
        try:
            data = committed_file(project.root, head, path)
        except GitError:
            continue
        if data is None:
            continue
        copy = folder / f"thread-{number}-file-{i}"
        copy.write_bytes(data)
        files[path] = str(copy)
        if item.source == "github" and item.line and i == 0:
            lines = data.decode("utf-8", errors="replace").splitlines()
            first = max(0, item.line - 1 - _AROUND)
            shown = lines[first : item.line + _AROUND]
            code = (
                "\n".join(f"{n} {text[:_WIDTH]}" for n, text in enumerate(shown, first + 1)) or None
            )
    return {
        "number": number,
        "from": "WADE's own review" if item.source == "report" else "GitHub",
        "paths": item.paths,
        "line": item.line,
        "outdated": item.outdated,
        "conversation": item.text[:8000],
        "full_conversation": str(conversation),
        "code": code,
        "full_files": files,
    }


def _included(item: FeedbackItem, rules: Exclusions) -> bool:
    return all(
        personal.included(path, rules) for path in item.paths
    ) and not personal.names_excluded(item.text, rules)


def _excerpts(
    project: Registration,
    repository: str,
    head: str,
    items: Sequence[FeedbackItem],
    rules: Exclusions,
) -> dict[str, CodeExcerpt]:
    """Only the right side of the current diff can point into this commit."""
    shown = {}
    files: dict[str, list[str]] = {}
    for item in items[:50]:
        if (
            item.source != "github"
            or item.outdated
            or not item.line
            or item.line < 1
            or not item.paths
        ):
            continue
        path = item.paths[0]
        if path not in files:
            files[path] = []
            try:
                data = committed_file(project.root, head, path, max_bytes=256_000)
                if data and b"\0" not in data:
                    files[path] = data.decode().split("\n")
                    if not files[path][-1]:
                        files[path].pop()
            except (GitError, ValueError):
                continue
        if item.line > len(files[path]):
            continue
        first = max(1, item.line - 2)
        lines = tuple(line[:_WIDTH].rstrip("\r") for line in files[path][first - 1 : item.line + 2])
        if not personal.names_excluded("\n".join(lines), rules):
            shown[item.id] = CodeExcerpt(
                first=first,
                lines=lines,
                url=f"https://{repository}/blob/{head}/{quote(path)}#L{item.line}",
            )
    return shown


def _kept_here(item: FeedbackItem, rules: Exclusions) -> str:
    """Why this conversation does not go to an assistant."""
    if not _included(item, rules):
        return "WADE did not send this one. It is about an excluded file."
    if item.answered:
        return "You answered last. It is the reviewer's turn."
    return ""


def _checked(answer: Opinions, sent: Sequence[FeedbackItem], tool: AIToolID) -> list[Suggestion]:
    """Keep each unambiguous answer and leave the other threads open for retry."""

    def usable(opinion: Opinion) -> bool:
        lines = opinion.text.strip().expandtabs(4).split("\n")
        return (
            0 < len(opinion.why.strip()) <= 600
            and project_tasks.one_line(" ".join(opinion.why.split()))
            and len(opinion.text) <= 4000
            and all(project_tasks.one_line(line) for line in lines if line)
            and bool(opinion.text.strip()) == (opinion.verdict != "decide")
        )

    opinions = {item.number: item for item in answer.comments}
    found = []
    for number, item in enumerate(sent, 1):
        opinion = opinions.get(number)
        if not opinion or not usable(opinion):
            found.append(
                Suggestion(
                    id=item.id,
                    revision=item.revision,
                    verdict="decide",
                    why="No usable answer yet. Ask again to retry this thread.",
                )
            )
            continue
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
        rules = personal.exclusions(project)
        known = self._fitting(selected.run, found, rules)
        allowed = [item for item in found.items if _included(item, rules)]
        excerpts = _excerpts(project, pr.key.repository, found.head, allowed, rules)
        choice, _ = heads_up.assistant()
        name = account_usage.usage_tool_name(choice.tool) if choice else ""
        return found.model_copy(
            update={
                "suggestions": known,
                "assistant": name,
                "excerpts": excerpts,
                "quotable": tuple(item.id for item in allowed),
            }
        )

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
            if why:
                here.append(
                    Suggestion(id=item.id, revision=item.revision, verdict="decide", why=why)
                )
            else:
                sent.append(item)
        kept = [item for item in before if item.by] + here

        def remember() -> None:
            with self._lock:
                self._known.pop(selected.run, None)
                self._known[selected.run] = _Known(found.head, rules, tuple(kept))
                while len(self._known) > _KEPT:
                    del self._known[next(iter(self._known))]

        if not sent:
            remember()
        base = pr.base_head or (run.trusted or run.preview.target).revision
        for start in range(0, len(sent), _MOST):
            batch = sent[start : start + _MOST]
            with TemporaryDirectory(prefix="wade-comments-") as folder:
                facts = {
                    "pr": {
                        "number": pr.key.number,
                        "base": pr.base,
                        "about": run.preview.task.title,
                    },
                    "comments": [
                        _context(project, found.head, item, Path(folder), number)
                        for number, item in enumerate(batch, 1)
                    ],
                }
                prompt = (
                    load_prompt_template("comment-advice.md")
                    + "\n"
                    + json.dumps(facts, ensure_ascii=False)
                )
                answer = ask_chat.consult(
                    choice,
                    prompt,
                    Opinions,
                    self._cancel,
                    stage="comments",
                    project=project.root,
                    readable_dirs=(Path(folder),),
                    inspection_range=f"{base}..{found.head}",
                    timeout_seconds=run.preview.recipe.helper_timeout_seconds,
                )
            kept.extend(_checked(answer, batch, choice.tool))
            remember()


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
