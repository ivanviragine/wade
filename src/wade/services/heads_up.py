"""The WADE check. At a chosen interval, an AI tool may point at one thing worth attention.

Code decides when it runs, which facts it reads and what its answer may point at. The answer is an
opinion about work that the page already shows. It opens a page there and starts nothing.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from crossby.ai_tools import account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import UsageStatus
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.models.activity import Exclusions
from wade.models.ask import AskChoice
from wade.models.cockpit import Card, JobView, Overview
from wade.models.config import ProviderID
from wade.models.daily import PullFact
from wade.models.heads_up import (
    REQUEST,
    Answer,
    CheckChange,
    CheckChoice,
    CheckPanel,
    CheckRecord,
    CheckStatus,
    Fix,
    HeadsUp,
    Note,
    RunCheck,
    SaveCheck,
    Subject,
    Topic,
)
from wade.models.reading import Advice, FailedChecks, ReadChecks
from wade.services import (
    account_limits,
    ask,
    ask_chat,
    briefing,
    cockpit,
    cockpit_actions,
    daily_views,
    job_alerts,
    job_views,
    page_settings,
    personal,
    project_tasks,
    repo_groups,
    visits,
)
from wade.services.account_limits import Limits
from wade.services.project_setup import SETUP_ERRORS
from wade.utils import desktop, safe_state
from wade.utils.filelock import file_lock
from wade.utils.templates import load_prompt_template

_FILE = "heads-up.json"
_SHOWN = f"~/.wade/personal/{_FILE}"
_EVERY = 30.0  # Seconds between looks at the clock while `wade ui` runs.
_AWAY = 3600.0  # Seconds without anyone at this computer or its page.
_FULL = 80  # Percent of an AI account. The rest is for work.
_USAGE_AGE = 300.0
_MOST = 30  # Pieces of work in one check.
_KEPT = 200
_HEADS_UPS = 3
_READ = 2  # PRs whose failed checks go along with one check.
_OUTPUT = 20_000  # Characters of their output, for each PR.
_LAST_RESULT = timedelta(days=1)

Facts = list[tuple[Topic, str]]
Evidence = dict[str, object]


def _load() -> CheckRecord:
    try:
        data = safe_state.read_state_file_strict(Path.home(), personal.PERSONAL, _FILE)
        return CheckRecord.model_validate_json(data)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return CheckRecord()
        raise personal.PersonalError(f"Cannot read {_SHOWN}.") from exc
    except ValidationError:
        raise personal.PersonalError(f"Invalid settings for the check. See {_SHOWN}.") from None


@contextmanager
def _locked() -> Iterator[CheckRecord]:
    """Two pages can be open. Only one of them may start the next check."""
    path = Path.home() / ".wade" / Path(*personal.PERSONAL) / _FILE
    with file_lock(path):
        yield _load()


def _save(record: CheckRecord) -> None:
    if not safe_state.atomic_write_state_file(
        Path.home(), personal.PERSONAL, _FILE, record.model_dump_json().encode()
    ):
        raise personal.PersonalError(f"Cannot save {_SHOWN}.")


def _choose(change: CheckChange) -> None:
    with _locked() as record:
        choice = record.choice.model_copy(update=change.model_dump(exclude_unset=True))
        _save(record.model_copy(update={"choice": choice}))


def _due(record: CheckRecord, now: datetime) -> bool:
    if record.choice.every is None:
        return False
    # A clock that went back must not stop the checks until it catches up.
    spent = now - record.started if record.started else None
    return spent is None or not timedelta() <= spent < timedelta(minutes=record.choice.every)


def _claim(now: datetime, *, asked: bool) -> bool:
    """Before the call, so that a failure counts as well and nothing repeats it at once."""
    with _locked() as record:
        if not asked and not _due(record, now):
            return False
        _save(record.model_copy(update={"started": now}))
        return True


def _mark(item: Subject) -> str:
    return " ".join((item.key, *item.runs))


def _stands(mark: str, item: Subject) -> bool:
    """Another failure beside the known ones is no news. A new attempt of one of them is."""
    key, *runs = mark.split(" ")
    return key == item.key and set(runs) <= set(item.runs)


def _told(record: CheckRecord, item: Subject) -> bool:
    return any(_stands(mark, item) for mark in record.told)


def _remember(item: Subject) -> bool:
    with _locked() as record:
        if _told(record, item):
            return False
        _save(record.model_copy(update={"told": (*record.told, _mark(item))[-_KEPT:]}))
        return True


def assistant() -> tuple[AskChoice | None, str]:
    """Whoever answers for WADE in the chat. Never quietly send work to another company."""
    settings = ask.settings()
    chosen = settings.default
    if not chosen:
        tool = next((tool for tool in ask_chat.SUPPORTED if tool in settings.tools), None)
        if not tool:
            return None, "Install Claude Code or Codex first."
        return AskChoice(tool=tool), ""
    name = account_usage.usage_tool_name(chosen.tool)
    if chosen.tool not in ask_chat.SUPPORTED:
        return None, f"{name} cannot run this. Choose Claude Code or Codex as your assistant."
    if chosen.tool not in settings.tools:
        return None, f"{name} is not installed. Choose another assistant."
    return chosen, ""


def _red(pull: PullFact) -> bool:
    open_ = pull.author and pull.state in ("draft", "ready")
    return bool(open_) and pull.checks in ("FAILURE", "ERROR")


def _pull(card: Card, pull: PullFact) -> Facts:
    number = f"PR #{pull.key.number}"
    if pull.state not in ("draft", "ready"):
        return []
    if not pull.author:
        who = pull.opened_by or "Someone"
        asks = pull.requested and pull.state == "ready"
        return [("reviews", f"{who} asks for your review of {number}")] if asks else []
    found: Facts = []
    if _red(pull):
        found.append(("ci", f"CI failed on {number}"))
    heard = briefing.said(pull, [s for s in briefing.answers(pull) if s.head == pull.head])
    if heard:
        found.append(("reviews", heard[2]))
    elif pull.decision == "CHANGES_REQUESTED" or pull.rejected:
        found.append(("reviews", f"Changes requested on {number}"))
    if pull.open_threads:
        threads = "1 open thread" if pull.open_threads == 1 else f"{pull.open_threads} open threads"
        found.append(("reviews", f"{threads} on {number}"))
    if card.work.mergeable:
        found.append(("merge", f"{number} is ready to merge into {pull.base}"))
    elif held := {"DIRTY": "conflicts with", "BEHIND": "is behind"}.get(pull.merge_state or ""):
        found.append(("merge", f"{number} {held} {pull.base}"))
    return found


def _task(card: Card) -> Facts:
    task = card.work.task
    if not task or card.group not in ("you", "todo") or task.closed or task.assigned is False:
        return []
    if task.blocked is not False or card.work.waiting_for or card.work.pulls:
        return []
    if card.work.uncertain:  # Another task may own its PR. Today asks to verify the link first.
        return []
    found: Facts = [("tasks", "Ready to start")]
    if task.due:
        found.append(("tasks", f"Due {task.due}"))
    if task.priority == 1:
        found.append(("tasks", "Urgent"))
    if card.work.unblocked:
        cause = card.work.cleared_by(card.work.places)
        found.append(
            ("tasks", f"Nothing blocks it since {cause}" if cause else "Nothing blocks it any more")
        )
    return found


def _card(card: Card, *, busy: bool) -> Facts:
    work = card.work
    found = [fact for pull in work.pulls for fact in _pull(card, pull)]
    if work.waiting_for:
        found.append(("reviews", "Waiting for a review from " + ", ".join(work.waiting_for)))
    if daily_views.local_feedback(work):
        found.append(("reviews", "WADE's own review has findings to read"))
    if not busy:
        if any(row.delivery and row.delivery.phase in ("parked", "decision") for row in work.local):
            found.append(("agents", "The work is paused"))
        found.extend(_task(card))
    return found


def _details(card: Card) -> dict[str, str | int]:
    found: dict[str, str | int] = {}
    if task := card.work.task:
        found["task"] = task.key.task_id
        found["status"] = task.current_status
        if task.estimate_minutes:
            found["estimate_minutes"] = task.estimate_minutes
    if len(card.work.pulls) == 1:
        [pull] = card.work.pulls
        found["pr_opened"] = pull.created_at.isoformat()
        if pull.added is not None and pull.deleted is not None:
            found["changed_lines"] = pull.added + pull.deleted
        if heard := briefing.said(pull, briefing.answers(pull)):
            found["last_answer"] = heard[0].isoformat()
    return found


def _sources(card: Card) -> tuple[tuple[str, tuple[str, ...]], ...]:
    work = card.work
    found = []
    for pull in work.pulls:
        readers = tuple(
            alias
            for alias in work.seen_by(pull)
            if not (part := work.parts.get(alias)) or pull.url not in part.observations
        )
        found.append((str(ProviderID.GITHUB), readers))
    if work.task:
        readers = tuple(
            alias
            for alias, part in work.parts.items()
            if part.lists and not part.linked and (part.task or work.task) == work.task
        )
        found.append((str(work.task.key.provider), readers))
    return tuple(found)


def _answered(view: Overview, item: Subject) -> bool:
    """Each task or PR needs current coverage from a repository that supplied it."""
    return all(
        any(
            {
                row.state
                for row in view.standup.coverage
                if row.source == source and row.project == alias
            }
            == {"current"}
            for alias in aliases
        )
        for source, aliases in item.sources
    )


def _key(title: str, facts: Sequence[str], details: dict[str, str | int], *work: str) -> str:
    """Advice about an estimate or a title does not outlive it, just like a fact."""
    return briefing.digest(*work, title, json.dumps([facts, details], sort_keys=True))


def _job(job: JobView, now: datetime) -> str | None:
    if job.live:
        if job.question or job.sign_in:
            return "WADE waits for your answer"
        if job.ready:
            return "The AI tool is done and waits for you to finish"
        if job.quiet:
            return f"The AI tool has written nothing since {job.quiet.astimezone():%H:%M}"
        return None
    if now - job.updated > _LAST_RESULT:
        return None
    if job.state in ("failed", "interrupted"):
        return f"{job.label} " + ("failed" if job.state == "failed" else "stopped unexpectedly")
    return f"{job.label} paused before the work was done" if job.unfinished else None


def subjects(
    cards: Sequence[Card], jobs: Sequence[JobView], choice: CheckChoice, now: datetime
) -> tuple[Subject, ...]:
    """Everything under the chosen topics, in the words of the page and with its order."""
    found = []
    topics = choice.topics
    for job in jobs if "agents" in topics else ():
        if fact := _job(job, now):
            details: dict[str, str | int] = {}
            details |= {"action": job.label, "since": job.updated.isoformat()}
            found.append(
                Subject(
                    key=_key(job.subject, (fact,), details, "job", job.id),
                    projects=(job.project,),
                    places=job.projects,
                    marks=job.marks,
                    title=job.subject,
                    facts=(fact,),
                    details=details,
                    label="Take a look",
                    job=job.id,
                )
            )
    live = {job.work for job in jobs if job.live}
    for card in cards:
        busy = bool(live & {card.key, *card.aliases})
        facts = tuple(text for topic, text in _card(card, busy=busy) if topic in topics)
        if facts:
            number = card.work.pr_number
            title, details = briefing.name_of(card.work, card.subject), _details(card)
            # Each red commit can have another cause, so it is news for someone who wants to know.
            red = [pull for pull in card.work.pulls if choice.explains and _red(pull)]
            heads = [pull.head for pull in red]
            places = (
                card.work.places if card.work.hides_task(card.work.holders) else card.work.holders
            )
            marks = {
                alias: repo_groups.mark([repo])
                for alias, repo in card.work.registrations.items()
                if alias in places
            }
            found.append(
                Subject(
                    key=_key(
                        title,
                        facts,
                        details,
                        "work",
                        card.work.project,
                        card.key,
                        json.dumps(marks, sort_keys=True),
                        *heads,
                    ),
                    projects=card.work.projects,
                    # Where a tracker does not show the task, only the others may name it.
                    places=places,
                    marks=marks,
                    together=bool(card.work.split()),
                    title=title,
                    facts=facts,
                    details=details,
                    label=f"Open PR #{number}" if number else "Open task",
                    sources=_sources(card),
                    work=card.key,
                    runs=tuple(briefing.digest(run) for pull in red for run in pull.failed),
                )
            )
    return tuple(found)


def _rules(view: Overview) -> dict[str, Exclusions]:
    """What this work was filtered by. An answer about work that is hidden since then is lost."""
    found = {}
    for card in view.cards:
        for alias, project in card.work.registrations.items():
            if alias not in found:
                cockpit_actions.verify_registration(project)
                found[alias] = personal.exclusions(project)
    return found


def _batch(found: Sequence[Subject], told: set[str]) -> tuple[Subject, ...]:
    """Old news fills only the space that is left, and everything keeps the page's order."""
    ranked = sorted(found, key=lambda item: item.key in told)[:_MOST]
    keys = {item.key for item in ranked}
    return tuple(item for item in found if item.key in keys)


def _failures(
    view: Overview, found: Sequence[Subject], told: set[str], rules: dict[str, Exclusions]
) -> dict[str, tuple[FailedChecks, Evidence]]:
    """What GitHub kept of the failed steps, for the first PRs that are news."""
    cards = {card.key: card for card in view.cards}
    read: dict[str, tuple[FailedChecks, Evidence]] = {}
    for item in found:
        card = cards.get(item.work or "")
        if not card or item.key in told or len(read) == _READ:
            continue
        for pull in filter(_red, card.work.pulls):
            number = pull.key.number
            # A shared task can have this PR in only one of its repositories.
            around = tuple(dict.fromkeys((*card.work.seen_by(pull), *item.projects)))
            if any(alias not in rules for alias in around):
                continue
            wanted = ReadChecks(action="checks", project=around[0], number=number)
            try:
                failed = cockpit.failed_checks(view, wanted)
            except SETUP_ERRORS:
                continue  # The rest of the check does not depend on it.
            evidence = _evidence(number, failed, [rules[alias] for alias in around])
            if evidence["checks"] and failed.head == pull.head:
                read[item.key] = failed.model_copy(update={"project": wanted.project}), evidence
                break
    return read


def _evidence(number: int, failed: FailedChecks, rules: Sequence[Exclusions]) -> Evidence:
    """Whole excerpts as the PR's page shows them. The others are only named.

    That is output that does not fit, or that mentions a file which stays on this computer.
    """

    def private(text: str) -> bool:
        return any(personal.names_excluded(text, rule) for rule in rules)

    left, rows, more = _OUTPUT, [], []
    for check in failed.checks:
        # A matrix can put a file into the name.
        name = "A check about private files" if private(check.name) else check.name
        output = f"{check.summary}\n{check.log}"
        size = len(output)
        # The file can be named long before the end that an excerpt keeps.
        if name != check.name or size > left or private(output) or private(check.whole):
            more.append(name)
            continue
        left -= size
        rows.append(check.model_dump(include={"name", "result", "summary", "log", "on_base"}))
    return {"pr": number, "checks": rows, "not_shown": more}


def _seen(failed: FailedChecks) -> tuple[str, ...]:
    """GitHub gives every attempt of a job its own address."""
    return tuple(
        sorted(
            briefing.digest("check", failed.head, c.name, c.result, c.url, c.on_base)
            for c in failed.checks
        )
    )


def _advice(fix: Fix, failed: FailedChecks, tool: AIToolID, number: int) -> Advice | None:
    cause = " ".join(fix.cause.split())
    instruction = fix.instruction.strip().expandtabs(4)
    if not 0 < len(cause) <= 600 or len(instruction) > 4000:
        return None
    if not all(project_tasks.one_line(line) for line in (cause, *instruction.split("\n")) if line):
        return None
    checks = _seen(failed)
    return Advice(
        head=failed.head,
        seen=briefing.digest(*checks),
        checks=checks,
        number=number,
        project=failed.project,
        by=tool,
        cause=cause,
        instruction=instruction,
    )


def _prompt(
    found: Sequence[Subject],
    told: set[str],
    choice: CheckChoice,
    tips: Sequence[str],
    failures: dict[str, tuple[FailedChecks, Evidence]],
    omitted: int = 0,
) -> str:
    rows = [
        {
            "number": number,
            "project": item.projects[0],
            "title": item.title[:300],
            "facts": item.facts,
            "details": item.details,
            "told": item.key in told,
            **({"failed": failures[item.key][1]} if item.key in failures else {}),
        }
        for number, item in enumerate(found)
    ]
    data = {
        "now": datetime.now().astimezone().isoformat(timespec="minutes"),
        "wish": choice.wish,
        "tips": tips,
        "subjects": rows,
        "omitted": omitted,
    }
    return load_prompt_template("heads-up.md") + "\n" + json.dumps(data, ensure_ascii=False)


def _checked(note: Note, found: Sequence[Subject], told: set[str]) -> Subject | None:
    """The work it points at. Anything that WADE did not send, or already said, is dropped."""
    title, text = note.title.strip(), note.text.strip()
    if not 0 <= note.subject < len(found) or found[note.subject].key in told:
        return None
    if not (0 < len(title) <= 160 and 0 < len(text) <= 600):
        return None
    if not project_tasks.one_line(title) or not project_tasks.one_line(text.replace("\n", " ")):
        return None
    return found[note.subject]


class Watch:
    """Runs inside `wade ui`. It asks nobody before the developer turned it on."""

    def __init__(
        self,
        repo: str | None,
        limits: Limits,
        page: job_alerts.Watch,
        *,
        refresh: Callable[[], Overview],
    ) -> None:
        self._repo = repo
        self._limits = limits
        self._page = page
        self._refresh = refresh
        self._running = threading.Lock()
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._kept: tuple[HeadsUp, ...] = ()  # Never saved. A new exclusion leaves no copy.
        self._next = 0.0
        self._at: datetime | None = None
        self._note = ""

    def tick(self) -> None:
        """The server calls this about twice a second. It must return at once."""
        if time.monotonic() >= self._next:
            self._next = time.monotonic() + _EVERY
            threading.Thread(target=self._scheduled, daemon=True).start()

    def stop(self) -> None:
        self._cancel.set()

    def status(self) -> CheckStatus:
        try:
            every = _load().choice.every
        except personal.PersonalError as exc:
            return CheckStatus(note=str(exc))
        return CheckStatus(
            every=every, at=self._at, note=self._note, running=self._running.locked()
        )

    def stamp(self) -> str:
        """Cheap enough for every poll. The page then asks for the rest."""
        return f"{self._running.locked()} {self._at} {self._note}"

    def shown(
        self, view: Overview, jobs: Sequence[JobView], hidden: frozenset[str]
    ) -> tuple[HeadsUp, ...]:
        """Only while everything it was about is still so."""
        with self._lock:
            kept = self._kept
        if not kept:
            return ()
        try:
            choice = _load().choice
        except personal.PersonalError:
            return ()
        now = subjects(view.cards, jobs, choice, datetime.now(UTC))
        found = []
        for item in kept:
            work = next((work for work in now if _stands(item.mark, work)), None)
            if work and item.key not in hidden:
                # Other repositories can list the same work by now.
                about = {"projects": work.places, "together": work.together, "marks": work.marks}
                found.append(item.model_copy(update=about))
        return tuple(found)

    def advise(self, failed: FailedChecks) -> FailedChecks:
        """Only while every failure it explains is still there, on this commit."""
        with self._lock:
            kept = [
                item.advice
                for item in self._kept
                if item.advice
                and failed.project is not None
                and item.advice.project == failed.project
                and item.projects
                and all(
                    failed.marks.get(alias) and failed.marks[alias] == item.marks.get(alias)
                    for alias in (item.projects if item.together else (failed.project,))
                )
            ]
        now = set(_seen(failed))
        advice = next(
            (
                a
                for a in kept
                if a.head == failed.head and a.number == failed.number and set(a.checks) <= now
            ),
            None,
        )
        return failed.model_copy(update={"advice": advice})

    def _nobody(self) -> bool:
        """Someone can work in an editor all afternoon without a look at this page."""
        away = self._page.unseen(time.monotonic())
        if away > _AWAY and (idle := desktop.idle()) is not None:
            away = min(away, idle.total_seconds())
        return away > _AWAY

    def _full(self, choice: AskChoice) -> str:
        """An unknown reading is not free capacity. Some accounts have no limits to read."""
        name = account_usage.usage_tool_name(choice.tool)
        unknown = f"Paused. WADE cannot read the limits of {name} now. You can still check now."
        usage = dict(self._limits.read(_USAGE_AGE)).get(choice.tool)
        if not usage:
            return unknown
        if usage.status in (UsageStatus.UNSUPPORTED, UsageStatus.NOT_SIGNED_IN):
            return ""  # Such as an API key. Without any access the call fails and costs nothing.
        # Some limits cover certain models, but nothing says reliably which. All of them count.
        for _, used in account_limits.windows(usage, datetime.now(UTC)):
            if used >= _FULL:
                return f"Paused. {name} has used {int(used)}% of a limit."
        unread = any(
            account_limits.percent(window) is None and not window.unlimited
            for window in usage.windows
        )
        return unknown if unread or usage.status != UsageStatus.AVAILABLE else ""

    def _scheduled(self) -> None:
        try:
            record = _load()
            if not _due(record, datetime.now(UTC)):
                return
            # A wait does not use up the check.
            if self._nobody():
                self._note = "Waiting until you are back."
                return
            choice, problem = assistant()
            if waits := problem or (self._full(choice) if choice else ""):
                self._note = waits
                return
            self.run(asked=False)
        except SETUP_ERRORS as exc:
            self._note = str(exc)[:300]
        except Exception:
            self._note = "The last check did not finish."

    def run(self, *, asked: bool) -> None:
        if not self._running.acquire(blocking=False):
            if asked:
                raise ConfigError("A check is already running.")
            return
        try:
            choice, problem = assistant()
            if not choice:
                raise ConfigError(problem)
            if _claim(datetime.now(UTC), asked=asked):
                self._note = self._look(choice, asked=asked)
                self._at = datetime.now(UTC)
        finally:
            self._running.release()

    def _look(self, choice: AskChoice, *, asked: bool) -> str:
        """One call at most. What it returns says why there is no heads-up."""
        view, record = self._refresh(), _load()
        jobs, now = job_views.recent(self._repo).jobs, datetime.now(UTC)
        known = subjects(view.cards, jobs, record.choice, now)
        every = tuple(item for item in known if _answered(view, item))
        hidden = visits.dismissed()
        told = {
            item.key
            for item in every
            if _told(record, item) or briefing.digest(_mark(item)) in hidden
        }
        found = _batch(every, told)
        if all(item.key in told for item in found):
            if not found and known:
                return "GitHub or your tracker did not answer."
            return "Nothing new." if found else "Nothing to look at."
        rules = _rules(view)
        failures = _failures(view, found, told, rules) if record.choice.explains else {}
        # Their texts can name a file, which never leaves this computer.
        tips = [tip.title for tip in briefing.tips(view.cards, jobs, hidden, now)]
        answer = ask_chat.consult(
            choice,
            _prompt(found, told, record.choice, tips, failures, len(every) - len(found)),
            Answer,
            self._cancel,
            stage="heads_up",
        )
        if not (note := answer.heads_up):
            return "Nothing needs you."
        subject = _checked(note, found, told)
        if not subject:
            return "Nothing needs you."
        if not self._holds(subject, view, rules):
            return "Your work changed during the check."
        if not asked and _load().choice.every is None:
            return ""  # They turned it off meanwhile.
        if not _remember(subject):
            return "Nothing new."
        read, evidence = failures.get(subject.key, (None, {}))
        number = evidence.get("pr")
        item = HeadsUp(
            key=briefing.digest(mark := _mark(subject)),
            mark=mark,
            at=datetime.now(UTC),
            by=choice.tool,
            projects=subject.places,
            marks=subject.marks,
            together=subject.together,
            title=note.title.strip(),
            text=" ".join(note.text.split()),
            about=subject.title,
            facts=subject.facts,
            label=subject.label,
            work=subject.work,
            job=subject.job,
            advice=_advice(note.fix, read, choice.tool, number)
            if read and note.fix and isinstance(number, int)
            else None,
        )
        with self._lock:
            self._kept = (item, *self._kept)[:_HEADS_UPS]
        if note.notify and not self._page.watched(time.monotonic()) and page_settings.load().notify:
            # The first line is WADE's own fact. The opinion follows it.
            desktop.notify(f"WADE · {subject.facts[0]}", f"{item.title}\n{item.text}"[:240])
        return ""

    def _holds(self, subject: Subject, view: Overview, rules: dict[str, Exclusions]) -> bool:
        """Much can change during the call, and nobody else reads the work while the page is hidden.

        Only an answer that would interrupt someone pays for this second reading.
        """
        try:
            if _rules(view) != rules:
                return False
        except SETUP_ERRORS:
            return False  # A repository was registered again or moved.
        view, jobs = self._refresh(), job_views.recent(self._repo).jobs
        now = subjects(view.cards, jobs, _load().choice, datetime.now(UTC))
        mark = _mark(subject)
        return any(_stands(mark, item) and _answered(view, item) for item in now)

    def respond(self, body: bytes, *, runs: bool) -> CheckPanel:
        try:
            request = REQUEST.validate_json(body)
        except ValidationError:
            raise ConfigError("Choose how often to check and at least one thing.") from None
        choice, problem = assistant()
        if isinstance(request, SaveCheck):
            if request.change.every and not choice:
                raise ConfigError(problem)
            _choose(request.change)
            self._note = ""
        elif isinstance(request, RunCheck):
            if not runs:
                raise ConfigError("Run wade ui online in your own terminal to check now.")
            self.run(asked=True)
        return CheckPanel(
            choice=_load().choice,
            status=self.status(),
            tool=choice.tool if choice else None,
            assistant=ask.describe(choice) if choice else "",
            problem=problem,
            desktop=desktop.supported() and page_settings.load().notify,
        )
