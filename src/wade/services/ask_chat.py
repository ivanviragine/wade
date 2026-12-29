"""Read-only chat turns. The browser owns the transcript and any editable draft."""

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
from wade.config.recipes import recipe_names, resolve_recipe
from wade.git.checkout import checkout_locations, is_github_repository, origin_repository
from wade.models.activity import Registration
from wade.models.ask import AskChoice
from wade.models.ask_chat import (
    REQUEST,
    Busy,
    Draft,
    Inspection,
    Lookup,
    Page,
    RecipeTools,
    Reference,
    Reply,
    Response,
    SetupReply,
    SetupTurn,
    Stop,
    Turn,
)
from wade.models.cockpit import Outcome, Overview
from wade.models.daily import Coverage, Daily, Work
from wade.models.defaults import CREDENTIAL
from wade.models.recipe import Participant, ResolvedRecipe, ReviewChoice
from wade.models.repo_groups import Scope
from wade.models.run import Attempt
from wade.models.task import Complexity
from wade.services import (
    account_limits,
    ask,
    ask_worktree,
    cockpit_actions,
    cockpit_settings,
    daily,
    daily_views,
    insights,
    outcomes,
    personal,
    personal_skills,
    preferences,
    project_tasks,
    receipts,
    repo_groups,
    user_defaults,
)
from wade.services.account_limits import Limits
from wade.services.delivery import runtime
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS, preferred_settings
from wade.utils.templates import load_prompt_template

SUPPORTED = (AIToolID.CLAUDE, AIToolID.CODEX)
_USAGE_AGE = 300.0  # Limits move slowly. A chat should not wait for them at every turn.
_PROJECTS = 5
_Reply = TypeVar("_Reply", bound=BaseModel)


def consult(
    choice: AskChoice,
    prompt: str,
    schema: type[_Reply],
    cancel: threading.Event,
    stage: Literal["ask_chat", "heads_up", "comments"] = "ask_chat",
    *,
    deadline: float | None = None,
) -> _Reply:
    """One fresh read-only call. Only a final, validated response comes back."""
    if cancel.is_set():
        raise ConfigError("Stopped.")
    with TemporaryDirectory(prefix="wade-ask-") as folder:
        request = runtime.request(choice, Path(folder), prompt, schema=schema)
        timeout = 180.0 if deadline is None else min(180.0, deadline - time.monotonic())
        if timeout < 1:
            raise ConfigError("Worktree inspection timed out. Ask about a smaller change.")
        request = request.model_copy(update={"timeout_seconds": timeout})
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
            root = Path.home() / ".wade" / "ask"
            runtime.record_usage(root, root, attempt)


def _stats(project: Registration, task: str | None, *, by_pr: bool = False) -> dict[str, object]:
    """Rebuild from the registered root. No browser-supplied rows or raw receipts."""
    try:
        cockpit_actions.verify_registration(project)
        data = outcomes.collect(str(project.root), offline=True, owner_history=True)
        cockpit_actions.verify_registration(project)
        report = insights.project(data, receipts.project(data, "pr" if by_pr else "task"))
    except (*SETUP_ERRORS, DeliveryError):
        return {"unavailable": True}
    return insights.brief(report, task)


def _lookup(query: Lookup, projects: dict[str, Registration], *, on_tasks: bool) -> str:
    """Use the same tracker as the page, even when Tasks and Today have different sources."""
    prefix, _, alias = query.project.partition("/")
    if prefix in {"@stats", "@pr-stats"} and alias in projects:
        return json.dumps(
            _stats(projects[alias], query.task, by_pr=prefix == "@pr-stats"), ensure_ascii=False
        )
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


def _usage(limits: Limits) -> list[dict[str, object]] | None:
    """The same facts as `crossby usage`. An unavailable reading never blocks an answer."""
    try:
        readings = limits.read(_USAGE_AGE)
    except Exception:
        return None
    tools = account_limits.summary(readings, datetime.now(UTC))
    return [item.model_dump(mode="json", exclude_none=True) for item in tools]


def _tools(recipe: ResolvedRecipe) -> RecipeTools:
    def of(person: Participant | None) -> AIToolID | None:
        return person.tool if person else None

    def reviewer(review: ReviewChoice | None) -> AIToolID | None:
        return of(review.reviewer) if review else None

    return RecipeTools(
        writer=recipe.writer.tool,
        planner=of(recipe.planner),
        reviewer=reviewer(recipe.implementation_review),
        plan_reviewer=reviewer(recipe.plan_review),
        compares=tuple(p.tool for p in recipe.alternatives) if recipe.alternatives else None,
        test_writer=of(recipe.test_writer),
        docs_writer=of(recipe.docs_writer),
    )


def _recipes(
    projects: dict[str, Registration], first: str | None
) -> dict[str, dict[str, dict[str, object]]]:
    """Which tool each recipe uses, so advice about a tool can name something to choose."""
    found = {}
    for alias in sorted(projects, key=lambda name: (name != first, name))[:_PROJECTS]:
        project, rows = projects[alias], {}
        try:
            # Another repository can sit at this path by now.
            if checkout_locations(project.root) != (project.root, project.common_dir):
                continue
            config = preferred_settings(project.root, project.common_dir)
            if config:
                config = user_defaults.resolve(config, user_defaults.read(project.root))
        except SETUP_ERRORS:
            continue
        if not config:
            continue
        for name in recipe_names(config):
            try:
                recipe = resolve_recipe(config, None, explicit=name, estimate=Complexity.MEDIUM)
            except ConfigError:
                continue  # For example a stage that this project requires.
            rows[name] = _tools(recipe).model_dump(mode="json", exclude_none=True)
        found[alias] = rows
    return found


def _work_page(page: Page, view: Daily) -> tuple[Page, Work | None]:
    """Use only work read by this conversation, even when the browser shows a wider view."""
    matches: dict[str, list[Work]] = {key: [] for key in page.work}
    for work in view.work:
        for key in cockpit_actions.addresses(work):
            if key in matches:
                matches[key].append(work)
    for found in matches.values():
        if len(found) == 1:
            work = found[0]
            return Page(
                name="Work",
                project=page.project if page.checkout else work.project,
                subject=daily_views.subject(work)[:350],
                task=work.task.key.task_id if work.task else None,
                pr=work.pr_number,
            ), work
    return Page(name="Work"), None


def _chat_coverage(source: Coverage, view: Daily, today: Overview | None) -> Coverage:
    """The offline flag describes how chat read Today, not the provider's health."""
    if source.gaps[:1] != ("offline",):
        return source
    # Reuse only the reason for a failed online refresh of this same observation.
    alias = source.project
    if (
        today
        and not today.offline
        and not today.saved
        and today.marks.get(alias) == view.marks[alias]
        and today.trackers.get(alias) == view.trackers.get(alias)
        and today.rules.get(alias) == view.rules.get(alias)
    ):
        for reading in today.standup.coverage:
            if (
                reading.project == alias
                and reading.source == source.source
                and reading.at == source.at
                and reading.state == source.state
                and reading.gaps
                and reading.gaps[0] != "offline"
            ):
                return source.model_copy(update={"gaps": (reading.gaps[0], *source.gaps[1:])})
    gaps = source.gaps[1:]
    if source.state == "unavailable":
        gaps = ("no saved observation", *gaps)
    return source.model_copy(update={"gaps": gaps})


def answer(
    repo: str | None,
    turn: Turn,
    cancel: threading.Event,
    limits: Limits,
    today: Overview | None = None,
) -> Reply:
    if turn.choice.tool not in SUPPORTED:
        raise ConfigError("Choose Claude Code or Codex for chat.")
    if not turn.question.strip():
        raise ConfigError("Enter a question.")
    ask.adapter_for(turn.choice)
    fixed = personal.selection(repo).alias if repo else None
    if fixed and (turn.group or turn.repo not in (None, fixed)):
        raise ConfigError("Use this page's repository.")
    scope = Scope(repo=fixed or turn.repo, project=turn.group)
    projects = {item.alias: item for item in repo_groups.covered(scope)}
    if turn.repo and turn.mark != repo_groups.mark(projects.values()):
        # What was said so far must not reach another repository that took its name.
        raise ConfigError(f"{turn.repo} is another repository now. Refresh, then start a new chat.")
    if (
        not fixed
        and not turn.repo
        and not turn.group
        and turn.mark != repo_groups.mark(projects.values())
    ):
        raise ConfigError("Your repositories changed meanwhile. Refresh, then ask again.")
    if turn.page.project and turn.page.project not in projects:
        raise ConfigError("This page is about another repository. Check the scope.")
    # Reapply local exclusions. Reuse the tracker's cache from Today for ordinary turns.
    view = daily.collect(scope, offline=True, every_open_pull=bool(turn.page.work))
    if view.marks != {name: repo_groups.mark([item]) for name, item in projects.items()}:
        raise ConfigError("Your repositories changed meanwhile. Refresh, then ask again.")
    summary = ask.summarize(view)
    summary = summary.model_copy(
        update={
            "coverage": tuple(_chat_coverage(source, view, today) for source in summary.coverage)
        }
    )
    page, work = _work_page(turn.page, view) if turn.page.name == "Work" else (turn.page, None)
    tree = (
        ask_worktree.attach(turn.page, work, projects, view.rules) if turn.page.checkout else None
    )
    facts = turn.model_dump(mode="json", include={"question", "history", "draft"})
    facts["page"] = page.model_dump(mode="json", exclude={"work", "checkout"})
    if tree:
        facts["worktree"] = tree.summary()
    facts["projects"] = sorted(projects)
    facts["today"] = summary.model_dump(mode="json", exclude_none=True)
    facts["recipes"] = _recipes(projects, page.project)
    facts["usage"] = _usage(limits)
    if page.name == "Usage":
        alias = page.project or (next(iter(projects)) if len(projects) == 1 else None)
        if alias and alias in projects:
            facts["stats"] = {alias: _stats(projects[alias], page.task)}
    prompt = load_prompt_template("ask-chat.md")
    if tree:
        prompt += "\n" + load_prompt_template("ask-worktree.md")
    prompt += "\n" + json.dumps(facts, ensure_ascii=False)

    def verify_scope() -> None:
        if projects != {item.alias: item for item in repo_groups.covered(scope)}:
            raise ConfigError("Your repositories changed meanwhile. Refresh, then ask again.")
        if tree:
            tree.verify()

    looked_up = False
    rounds = 2 if tree else 0
    # Share the existing two-call time allowance across file and tracker follow-ups.
    deadline = time.monotonic() + 360 if tree else None
    while True:
        verify_scope()
        response = consult(
            turn.choice, prompt, Inspection if rounds else Response, cancel, deadline=deadline
        )
        if cancel.is_set():
            raise ConfigError("Stopped.")
        files = response.files if isinstance(response, Inspection) else ()
        if not files and not response.lookup:
            break
        if response.lookup:
            if looked_up:
                break
            looked_up = True
            # Tasks can show every repository. Each reads its own project tracker.
            shown = page.project or response.lookup.project
            on_tasks = page.project_tracker and response.lookup.project == shown
            if response.lookup.project.startswith(("@stats/", "@pr-stats/")):
                prompt += "\nLocal stats lookup "
            else:
                prompt += "\nProject tracker lookup " if on_tasks else "\nPersonal tracker lookup "
            prompt += response.lookup.model_dump_json()
            verify_scope()
            prompt += "\nResult " + _lookup(response.lookup, projects, on_tasks=on_tasks)
        if tree and files:
            assert deadline is not None
            verify_scope()
            rounds -= 1
            prompt += "\nWorktree results " + json.dumps(
                tree.inspect(files, cancel, deadline), ensure_ascii=False
            )
            prompt += f"\nFile requests remaining: {rounds} batches."
    if tree:
        verify_scope()
    if cancel.is_set():
        raise ConfigError("Stopped.")
    if not response.answer.strip() or len(response.answer) > 16000 or response.lookup:
        raise ConfigError(
            "The assistant returned an incomplete answer. Try a more specific question."
        )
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
            raise ConfigError(
                "The assistant returned an invalid draft. Ask for a shorter task."
            ) from None
        if not project_tasks.one_line(draft.title) or any(
            not project_tasks.one_line(label) for label in draft.labels
        ):
            raise ConfigError("Ask for a single-line title and labels.")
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

    def __init__(self, limits: Limits) -> None:
        self._limits = limits
        self._lock = threading.Lock()
        self._current: tuple[str, threading.Event] | None = None

    def stop(self, identifier: str | None = None) -> None:
        with self._lock:
            if self._current and identifier in (None, self._current[0]):
                self._current[1].set()

    def respond(
        self, repo: str | None, body: bytes, today: Overview | None = None
    ) -> Reply | SetupReply | Busy | Outcome:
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
            if isinstance(turn, SetupTurn):
                return _setup(repo, turn, cancel)
            return answer(repo, turn, cancel, self._limits, today)
        finally:
            with self._lock:
                self._current = None
