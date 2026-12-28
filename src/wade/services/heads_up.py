"""The WADE check. At a chosen interval, an AI tool may point at one thing worth attention.

Code decides when it runs, which facts it reads and what its answer may point at. The answer is an
opinion about work that the page already shows. It opens a page there and starts nothing.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path

from crossby.ai_tools import account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import UsageStatus
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.git.checkout import origin_repository
from wade.models.activity import Exclusions
from wade.models.ask import AskChoice
from wade.models.cockpit import Card, JobView, Overview, Share, Standing
from wade.models.config import ProviderID
from wade.models.daily import PullFact, TrackerReading, Work, latest_task_reading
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
from wade.models.repo_groups import Scope
from wade.services import (
    account_limits,
    ai_choices,
    ask,
    ask_chat,
    briefing,
    cockpit,
    cockpit_actions,
    daily_delivery,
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
    data = record.model_dump(mode="json")
    if record.choice.project is None:
        del data["choice"]["project"]  # Another copy of WADE may not know it yet.
    if not safe_state.atomic_write_state_file(
        Path.home(), personal.PERSONAL, _FILE, json.dumps(data).encode()
    ):
        raise personal.PersonalError(f"Cannot save {_SHOWN}.")


def _choose(
    change: CheckChange,
    *,
    expected: CheckChoice | None = None,
    verify: Callable[[], None] | None = None,
) -> CheckChoice:
    with _locked() as record:
        if expected is not None and expected != record.choice:
            raise ConfigError("Your check settings changed. Open Check again and retry.")
        choice = record.choice.model_copy(update=change.model_dump(exclude_unset=True))
        if verify:
            verify()
        _save(record.model_copy(update={"choice": choice}))
        return choice


def _due(record: CheckRecord, now: datetime) -> bool:
    if record.choice.every is None:
        return False
    # A clock that went back must not stop the checks until it catches up.
    spent = now - record.started if record.started else None
    return spent is None or not timedelta() <= spent < timedelta(minutes=record.choice.every)


def _claim(
    now: datetime,
    *,
    asked: bool,
    wanted: CheckChoice,
    elsewhere: Callable[[CheckChoice], bool],
) -> bool:
    """Before the call, so that a failure counts as well and nothing repeats it at once."""
    with _locked() as record:
        if record.choice != wanted or (not asked and (not _due(record, now) or elsewhere(wanted))):
            return False
        _save(record.model_copy(update={"started": now}))
        return True


def _release_turn(started: datetime, wanted: CheckChoice) -> None:
    with _locked() as record:
        if record.started == started and record.choice == wanted:
            _save(record.model_copy(update={"started": None}))


def _mark(item: Subject) -> str:
    return " ".join((item.key, *item.runs))


def _stands(mark: str, item: Subject) -> bool:
    """Another failure beside the known ones is no news. A new attempt of one of them is."""
    key, *runs = mark.split(" ")
    return key == item.key and set(runs) <= set(item.runs)


def _told(record: CheckRecord, item: Subject) -> bool:
    return any(_stands(mark, item) for mark in record.told)


def _remember(item: Subject, choice: CheckChoice) -> bool:
    with _locked() as record:
        if record.choice != choice or _told(record, item):
            return False
        _save(record.model_copy(update={"told": (*record.told, _mark(item))[-_KEPT:]}))
        return True


def assistant() -> tuple[AskChoice | None, str]:
    """Whoever answers for WADE in the chat."""
    return _assistant(ask.preference())


def _assistant(chosen: AskChoice | None) -> tuple[AskChoice | None, str]:
    installed = ai_choices.interactive()
    if not chosen:
        tool = next((tool for tool in ask_chat.SUPPORTED if tool in installed), None)
        if not tool:
            return None, "Install Claude Code or Codex first."
        return AskChoice(tool=tool), ""
    name = account_usage.usage_tool_name(chosen.tool)
    if chosen.tool not in ask_chat.SUPPORTED:
        return None, f"{name} cannot run this. Choose Claude Code or Codex as your assistant."
    if chosen.tool not in installed:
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


def _pull_coverage(work: Work) -> tuple[tuple[str, ...], ...]:
    readers = []
    for pull in work.pulls:
        visible = work.seen_by(pull)
        observed = work.pull_sources.get(pull.url, visible)
        readers.append(tuple(alias for alias in visible if alias in observed))
    return tuple(readers)


def _task_coverage(work: Work) -> tuple[str, str | None] | None:
    return (str(work.task.key.provider), work.task_source) if work.task else None


def _readings(view: Overview) -> set[tuple[str, str]]:
    current = {(row.source, row.project) for row in view.standup.coverage if row.state == "current"}
    stale = {(row.source, row.project) for row in view.standup.coverage if row.state != "current"}
    return current - stale


def _observed_jobs(view: Overview, jobs: Sequence[JobView]) -> tuple[JobView, ...]:
    """Repository-backed jobs need a current local reading even without a work card."""
    found = []
    for job in jobs:
        if job.projects is None:
            if not job.approved_registry or job.approved_registry != view.registered:
                continue
        elif not all(
            alias in view.trackers
            and alias in view.marks
            and job.marks.get(alias) == view.marks[alias]
            for alias in job.projects
        ):
            continue
        # The check only shares the state of a conversation. The question stays in its own job.
        if job.conversation:
            job = job.model_copy(update={"label": "Ask WADE", "subject": "Ask WADE"})
        found.append(job)
    return tuple(found)


def _current(
    readings: set[tuple[str, str]],
    task: tuple[str, str | None] | None,
    pulls: tuple[tuple[str, ...], ...],
) -> bool:
    return (task is None or (task[0], task[1] or "") in readings) and all(
        any((ProviderID.GITHUB, alias) in readings for alias in places) for places in pulls
    )


def _answered(readings: set[tuple[str, str]], item: Subject) -> bool:
    return _current(readings, item.task_coverage, item.pull_coverage)


def _latest_task(work: Work, readings: set[tuple[str, str]]) -> Work:
    observed = {
        alias: task
        for alias, (_, task) in work.task_observations.items()
        if (task.key.provider, alias) in readings
    }
    if not (latest := latest_task_reading(observed, observed.values())):
        return work
    alias, task = latest
    registration, _ = work.task_observations[alias]
    if (work.task_source, work.task) == (alias, task):
        return work
    unblocked = (
        work.unblocked
        if work.dependencies_match(task) and not task.closed and task.blocked is False
        else None
    )
    parts = {
        name: part.model_copy(update={"task": work.task}) if part.lists and not part.task else part
        for name, part in work.parts.items()
    }
    return work.model_copy(
        update={
            "task": task,
            "task_source": alias,
            "parts": parts,
            "registrations": {**work.registrations, alias: registration},
            "unblocked": unblocked,
            "unblocked_in": work.unblocked_in if unblocked else (),
        }
    )


def _fresh_cards(readings: set[tuple[str, str]], cards: Sequence[Card]) -> tuple[Card, ...]:
    """Use verified tracker observations and keep independent PR evidence."""
    found = []
    for card in cards:
        work = _latest_task(card.work, readings)
        if work is not card.work:
            card = card.model_copy(update={"work": work, "subject": daily_views.subject(work)})
        if work.pulls and not _current(readings, _task_coverage(work), ()):
            parts = {
                alias: part.model_copy(update={"lists": False, "task": None})
                for alias, part in work.parts.items()
            }
            work = work.model_copy(
                update={"task": None, "task_source": None, "unblocked": None, "parts": parts}
            )
            card = card.model_copy(update={"work": work, "subject": daily_views.subject(work)})
        if work.unblocked:
            verified = any(
                (ProviderID.GITHUB, alias) in readings
                for alias in work.unblocked_in
                if alias in work.places and alias in work.pull_sources.get(work.unblocked.url, ())
            )
            if not verified:
                work = work.model_copy(update={"unblocked": None, "unblocked_in": ()})
                card = card.model_copy(update={"work": work})
        found.append(card)
    return tuple(found)


def _tip_cards(cards: Sequence[Card], readings: set[tuple[str, str]]) -> tuple[Card, ...]:
    """A tip can choose a repository other than the one that observed the grouped task."""
    safe = []
    for card in cards:
        work = card.work
        if work.task:
            source = work.task.key.provider
            parts = {
                alias: part
                if (source, alias) in readings and not part.linked
                else part.model_copy(update={"lists": False, "task": None})
                for alias, part in work.parts.items()
            }
            work = work.model_copy(update={"parts": parts})
            card = card.model_copy(update={"work": work})
        safe.append(card)
    return tuple(safe)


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


def _parts(card: Card, names: set[str]) -> Iterator[Card]:
    """A shared task with only what these repositories have of it, one after the other."""
    holders = card.work.holders
    mine = [alias for alias in holders if alias in names]
    work = card.work
    observations = {alias: item for alias, item in work.task_observations.items() if alias in names}
    source = work.task_source if work.task_source in names else None
    if (
        names.issuperset(work.places)
        and not work.hides_task(mine)
        and (not work.task_source or source)
    ):
        yield card.model_copy(
            update={"work": work.model_copy(update={"task_observations": observations})}
        )
        return
    # Without a selected holder, a task already in progress elsewhere must not be offered again.
    if not mine:
        return
    task = work.task if source else None
    if work.task and not source:
        readings = [
            (alias, observed)
            for alias, part in work.parts.items()
            if alias in names
            and part.lists
            and not part.linked
            and (observed := part.task or work.task)
        ]
        if readings:
            source, task = max(readings, key=lambda row: row[1].observed_at)
    if (
        source
        and source in mine
        and not (work.local or work.pulls or work.commits or work.follow_ups)
    ):
        # Multiple trackers can list the same task. Prefer one selected observation.
        mine = [source]
    separate = set(work.split())
    whole = [alias for alias in mine if alias not in separate]
    if len(whole) == len(mine) and (not source or source in whole):
        # Equivalent local observations can share one notice.
        own = card.work.only(source or whole[0])
        own.also = tuple(alias for alias in whole if alias != own.project)
        own.registrations = {a: found for a, found in card.work.registrations.items() if a in whole}
        own.parts = {a: work.parts[a] for a in whole if a in work.parts}
        own.task_observations = observations
        if work.dependencies_match(own.task):
            own.unblocked_in = tuple(a for a in work.unblocked_in if a in whole)
            own.unblocked = work.unblocked if own.unblocked_in else None
        urls = [pull.url for pull in own.pulls]
        if own.unblocked:
            urls.append(own.unblocked.url)
        own.pull_sources = {
            url: tuple(a for a in work.pull_sources.get(url, ()) if a in whole) for url in urls
        }
        own.waiting_for, own.mergeable = card.work.waiting_for, card.work.mergeable
        yield card.model_copy(update={"work": own, "shares": {}})
        return
    source_pulls = work.only(source).pulls if source and source in mine else None
    for alias in mine:
        share = card.shares.get(alias, card)
        own = work.only(alias)
        own.task_observations = observations
        if (
            alias != source
            and not (own.local or own.commits or own.follow_ups)
            and own.pulls == source_pulls
        ):
            continue  # The selected task reader already has the same PR observation.
        own.waiting_for = share.waiting_for if isinstance(share, Share) else work.waiting_for
        own.mergeable = daily_delivery.mergeable(own) and not any(
            daily_delivery.refused(work, pull) for pull in own.pulls
        )
        subject = share.subject
        if task and source and source != alias:
            if not work.dependencies_match(task):
                own.unblocked, own.unblocked_in = None, ()
            own.task, own.task_source = task, source
            subject = daily_views.subject(own)
            own.also = (source,)
            if project := work.registrations.get(source):
                own.registrations[source] = project
        stands = {name: getattr(share, name) for name in Standing.model_fields}
        yield card.model_copy(update={**stands, "subject": subject, "work": own, "shares": {}})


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
            task_source = card.work.task_source
            borrows_task = task_source is not None and task_source not in card.work.projects
            places = (
                card.work.places
                if borrows_task or card.work.hides_task(card.work.holders)
                else card.work.holders
            )
            if task_source and task_source not in places:
                places = (*places, task_source)
            title, details = briefing.name_of(card.work, card.subject), _details(card)
            # Each red commit can have another cause, so it is news for someone who wants to know.
            red = [pull for pull in card.work.pulls if choice.explains and _red(pull)]
            heads = [pull.head for pull in red]
            marks = {
                alias: repo_groups.mark([project])
                for alias in places
                if (project := card.work.registrations.get(alias))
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
                    together=bool(card.work.split()) or borrows_task,
                    marks=marks,
                    title=title,
                    facts=facts,
                    details=details,
                    label=f"Open PR #{number}" if number else "Open task",
                    pull_coverage=_pull_coverage(card.work),
                    task_coverage=_task_coverage(card.work),
                    work=card.key,
                    runs=tuple(briefing.digest(run) for pull in red for run in pull.failed),
                )
            )
    return tuple(found)


def _rules(cards: Sequence[Card]) -> dict[str, Exclusions]:
    """What this work was filtered by. An answer about work that is hidden since then is lost."""
    found = {}
    end = time.monotonic() + 8.0
    registered = {project.alias: project for project in personal.registry().projects}
    for card in cards:
        for alias, project in card.work.registrations.items():
            if alias not in found:
                cockpit_actions.verify_registration(project, end=end, registered=registered)
                found[alias] = personal.exclusions(project)
    return found


def _same_settings(view: Overview, cards: Sequence[Card], covered: set[str]) -> bool:
    registrations = {
        alias: project
        for card in cards
        for alias, project in card.work.registrations.items()
        if alias in covered
    }
    end = time.monotonic() + 8.0
    registered = {project.alias: project for project in personal.registry().projects}
    origins = {}
    for alias in sorted(covered):
        project = registrations.get(alias) or registered.get(alias)
        if not project or view.marks.get(alias) != repo_groups.mark([project]):
            return False
        try:
            cockpit_actions.verify_registration(project, end=end, registered=registered)
            stamp = personal.settings_stamp(project)
            origin = origin_repository(project.root, end=end)
        except SETUP_ERRORS:
            return False
        origins[alias] = project, origin, stamp
    # A slow Git checkout must not leave settings read for another repository stale.
    latest = {project.alias: project for project in personal.registry().projects}
    for alias, (project, origin, _) in origins.items():
        if latest.get(alias) != project:
            return False
        try:
            tracker, exclusions = personal.effective_settings(
                project, origin, keep_pr_evidence=True
            )
        except SETUP_ERRORS:
            return False
        if exclusions != view.rules.get(alias) or view.trackers.get(alias) != TrackerReading(
            tracker=tracker, origin=origin
        ):
            return False
    try:
        if any(personal.settings_stamp(p) != stamp for p, _, stamp in origins.values()):
            return False
    except SETUP_ERRORS:
        return False
    final = {project.alias: project for project in personal.registry().projects}
    return all(final.get(alias) == project for alias, (project, _, _) in origins.items())


def _batch(found: Sequence[Subject], told: set[str]) -> tuple[Subject, ...]:
    """Old news fills only the space that is left, and everything keeps the page's order."""
    ranked = sorted(found, key=lambda item: item.key in told)[:_MOST]
    keys = {item.key for item in ranked}
    return tuple(item for item in found if item.key in keys)


def _failures(
    view: Overview,
    cards: Sequence[Card],
    found: Sequence[Subject],
    told: set[str],
    rules: dict[str, Exclusions],
) -> dict[str, tuple[FailedChecks, Evidence]]:
    """What GitHub kept of the failed steps, for the first PRs that are news.

    The cards have only what the check may see. A shared task can be several of them.
    """
    parts = {(card.key, card.work.projects): card for card in cards}
    read: dict[str, tuple[FailedChecks, Evidence]] = {}
    for item in found:
        card = parts.get((item.work or "", item.projects))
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
        refresh: Callable[[Collection[str]], Overview],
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

    def _elsewhere(self, choice: CheckChoice, *, blocking: bool = True) -> bool:
        """A page for one repository cannot do the check of a project with others.

        It must not take the turn of a page that can.
        """
        if not self._repo:
            return False
        _, covered = repo_groups.select(Scope(project=choice.project), blocking=blocking)
        return covered != (personal.selection(self._repo),)

    def _jobs(self, choice: CheckChoice, opened: tuple[str, ...] = ()) -> tuple[JobView, ...]:
        scope = self._repo or (
            Scope(project=choice.project) if choice.project is not None else None
        )
        return job_views.recent(scope, opened).jobs

    def _within(
        self,
        choice: CheckChoice,
        cards: Sequence[Card],
        jobs: Sequence[JobView],
        *,
        marks: dict[str, str] | None = None,
    ) -> tuple[tuple[Card, ...], tuple[JobView, ...]]:
        """The work of the project that the developer chose for the check."""
        if choice.project is None:
            return tuple(cards), tuple(jobs)
        selected = marks if marks is not None else self._coverage(choice)
        assert selected is not None
        names = set(selected)
        return (
            tuple(part for card in cards for part in _parts(card, names)),
            tuple(
                job
                for job in jobs
                if job.projects
                and all(
                    alias in selected and job.marks.get(alias) == selected[alias]
                    for alias in job.projects
                )
            ),
        )

    def _coverage(self, choice: CheckChoice, *, blocking: bool = True) -> dict[str, str] | None:
        """The repositories of that project, or None for all of them.

        A project that is gone stops the check. It must not start to read everything instead.
        A page for one repository looks at that one, if it belongs to the project.
        """
        if choice.project is None:
            return None
        try:
            _, covered = repo_groups.select(Scope(project=choice.project), blocking=blocking)
        except personal.PersonalError as exc:
            raise ConfigError(f"{exc} Choose what WADE should look at.") from None
        if not (marks := {p.alias: repo_groups.mark([p]) for p in covered}):
            raise ConfigError("The project of this check has no repositories yet.")
        if not self._repo:
            return marks
        if (here := personal.selection(self._repo).alias) not in marks:
            raise ConfigError(
                "The check looks at a project without this repository. "
                "Run wade ui without --repo to change that."
            )
        return {here: marks[here]}

    def _scope_mark(self, marks: dict[str, str] | None) -> str:
        """Bind a click to the repositories the Check panel read."""
        if marks is None:
            _, selected = repo_groups.select(self._repo)
        else:
            selected = tuple(
                project for project in personal.registry().projects if project.alias in marks
            )
            if {p.alias: repo_groups.mark([p]) for p in selected} != marks:
                raise ConfigError("The repositories of this check changed. Reopen Check and retry.")
        return repo_groups.mark(selected)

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
            marks = self._coverage(choice)
            if any(view.marks.get(name) != mark for name, mark in (marks or {}).items()):
                return ()
            listed = {job.id for job in jobs}
            missing = tuple(item.job for item in kept if item.job and item.job not in listed)
            if missing:
                jobs = (*jobs, *(job for job in self._jobs(choice, missing) if job.id in missing))
            cards, jobs = self._within(choice, view.cards, jobs, marks=marks)
        except (personal.PersonalError, ConfigError):
            return ()
        readings = _readings(view)
        now = subjects(
            _fresh_cards(readings, cards), _observed_jobs(view, jobs), choice, datetime.now(UTC)
        )
        found = []
        for item in kept:
            work = next(
                (work for work in now if _stands(item.mark, work) and _answered(readings, work)),
                None,
            )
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
            if self._elsewhere(record.choice):
                self._note = "The check looks at a project. It runs in wade ui without --repo."
                return
            # A wait does not use up the check.
            if self._nobody():
                self._note = "Waiting until you are back."
                return
            choice, problem = assistant()
            if waits := problem or (self._full(choice) if choice else ""):
                self._note = waits
                return
            self.run(asked=False, expected=record.choice, expected_assistant=choice)
        except SETUP_ERRORS as exc:
            self._note = str(exc)[:300]
        except Exception:
            self._note = "The last check did not finish."

    def run(
        self,
        *,
        asked: bool,
        expected: CheckChoice | None = None,
        expected_assistant: AskChoice | None = None,
        expected_scope: str | None = None,
    ) -> None:
        if not self._running.acquire(blocking=False):
            if asked:
                raise ConfigError("A check is already running.")
            return
        try:
            preference = ask.preference()
            choice, problem = _assistant(preference)
            if not choice:
                raise ConfigError(problem)
            if ask.preference() != preference or (
                expected_assistant is not None and expected_assistant != choice
            ):
                raise ConfigError("Your assistant changed. Open Check again and retry.")
            wanted = _load().choice
            if expected is not None and expected != wanted:
                raise ConfigError("Your check settings changed. Open Check again and retry.")
            marks = self._coverage(wanted)
            if expected_scope is not None and self._scope_mark(marks) != expected_scope:
                raise ConfigError("The repositories of this check changed. Reopen Check and retry.")
            elsewhere = self._elsewhere(wanted)
            if elsewhere and not asked:
                self._note = "The check looks at a project. It runs in wade ui without --repo."
                return
            started = datetime.now(UTC)
            if not elsewhere and not _claim(
                started, asked=asked, wanted=wanted, elsewhere=self._elsewhere
            ):
                if asked:
                    raise ConfigError("Your check settings changed. Open Check again and retry.")
                return
            turn = None if elsewhere else started
            try:
                self._note = self._look(
                    choice,
                    wanted=wanted,
                    asked=asked,
                    turn=turn,
                    preference=preference,
                    expected_scope=expected_scope,
                )
                self._at = datetime.now(UTC)
            finally:
                if self._repo and turn is not None:
                    with suppress(*SETUP_ERRORS):
                        if self._elsewhere(wanted):
                            _release_turn(turn, wanted)
        finally:
            self._running.release()

    def _look(
        self,
        choice: AskChoice,
        *,
        wanted: CheckChoice,
        asked: bool,
        turn: datetime | None,
        preference: AskChoice | None,
        expected_scope: str | None,
    ) -> str:
        """One call at most. What it returns says why there is no heads-up."""
        # Read and project from one set of repository identities.
        marks = self._coverage(wanted)
        if expected_scope is not None and self._scope_mark(marks) != expected_scope:
            if turn is not None:
                _release_turn(turn, wanted)
            raise ConfigError("The repositories of this check changed. Reopen Check and retry.")
        view, record = self._refresh(tuple(marks or ())), _load()
        if expected_scope is not None and marks is None:
            observed_mark = (
                view.marks.get(personal.selection(self._repo).alias)
                if self._repo
                else view.registered
            )
            if observed_mark != expected_scope:
                if turn is not None:
                    _release_turn(turn, wanted)
                return "The repositories of this check changed. Reopen Check and retry."
        if turn is not None and self._elsewhere(wanted):
            _release_turn(turn, wanted)
            turn = None
            if not asked:
                return "The check looks at a project. It runs in wade ui without --repo."
        if record.choice != wanted or any(
            view.marks.get(name) != mark for name, mark in (marks or {}).items()
        ):
            return "Your settings changed during the check."
        cards, jobs = self._within(wanted, view.cards, self._jobs(wanted), marks=marks)
        now = datetime.now(UTC)
        readings = _readings(view)
        cards = _fresh_cards(readings, cards)
        jobs = _observed_jobs(view, jobs)
        known = subjects(cards, jobs, record.choice, now)
        every = tuple(item for item in known if _answered(readings, item))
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
        observed = _rules(cards)
        rules = {alias: view.rules.get(alias) for alias in observed}
        if rules != observed:
            return "Your settings changed during the check."
        failures = _failures(view, cards, found, told, observed) if record.choice.explains else {}
        # Their texts can name a file, which never leaves this computer.
        current = tuple(
            card
            for card in cards
            if _current(readings, _task_coverage(card.work), _pull_coverage(card.work))
        )
        if jobs:
            opened = tuple(item.job for item in found if item.job)
            _, jobs = self._within(wanted, (), self._jobs(wanted, opened), marks=marks)
            jobs = _observed_jobs(view, jobs)
            verified = {item.key: item.marks for item in subjects((), jobs, wanted, now)}
            if any(item.job and verified.get(item.key) != item.marks for item in found):
                return "Your work changed during the check."
        tips = briefing.tips(_tip_cards(current, readings), jobs, hidden, now)
        shared_chat = any(job.approved_registry for job in jobs)
        covered = {alias for item in found for alias in item.places or ()}
        covered.update(alias for tip in tips for alias in (*(tip.projects or ()), *tip.also))
        tipped = {tip.work for tip in tips}
        covered.update(
            card.work.task_source
            for card in current
            if card.key in tipped and card.work.task_source
        )
        prompt = _prompt(
            found,
            told,
            record.choice,
            [tip.title for tip in tips],
            failures,
            len(every) - len(found),
        )
        if self._coverage(wanted) != marks:
            return "Your settings changed during the check."
        if turn is not None and self._elsewhere(wanted):
            _release_turn(turn, wanted)
            if not asked:
                return "The check looks at a project. It runs in wade ui without --repo."
        # Finish operations that can wait on another project or a slow Git checkout.
        # The last project check declines a busy write instead of waiting through it.
        if _rules(cards) != observed or not _same_settings(view, cards, covered):
            return "Your settings changed during the check."
        try:
            final_marks = self._coverage(wanted, blocking=False)
            if turn is not None and self._repo and self._elsewhere(wanted, blocking=False):
                _release_turn(turn, wanted)
                if not asked:
                    return "The check looks at a project. It runs in wade ui without --repo."
        except BlockingIOError:
            return "Your projects are changing. Check again when they are ready."
        if (
            final_marks != marks
            or (expected_scope is not None and self._scope_mark(final_marks) != expected_scope)
            or (shared_chat and self._scope_mark(None) != view.registered)
            or ask.preference() != preference
            or _load().choice != wanted
        ):
            return "Your settings changed during the check."
        answer = ask_chat.consult(
            choice,
            prompt,
            Answer,
            self._cancel,
            stage="heads_up",
        )
        if not (note := answer.heads_up):
            return "Nothing needs you."
        subject = _checked(note, found, told)
        if not subject:
            return "Nothing needs you."
        if (
            not self._holds(subject, view, observed, wanted, marks, covered)
            or ask.preference() != preference
        ):
            return "Your work changed during the check."
        if not asked and _load().choice.every is None:
            return ""  # They turned it off meanwhile.
        if not _remember(subject, wanted):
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

    def _holds(
        self,
        subject: Subject,
        view: Overview,
        rules: dict[str, Exclusions],
        choice: CheckChoice,
        marks: dict[str, str] | None,
        covered: set[str],
    ) -> bool:
        """Much can change during the call, and nobody else reads the work while the page is hidden.

        Only an answer that would interrupt someone pays for this second reading.
        """
        try:
            cards, _ = self._within(choice, view.cards, (), marks=marks)
            if _rules(_fresh_cards(_readings(view), cards)) != rules:
                return False
            if _load().choice != choice or self._coverage(choice) != marks:
                return False
            trackers = {alias: view.trackers[alias] for alias in covered}
            view = self._refresh(tuple(marks or ()))
            if any(view.trackers.get(alias) != expected for alias, expected in trackers.items()):
                return False
            if _load().choice != choice or self._coverage(choice) != marks:
                return False
            if any(view.marks.get(name) != mark for name, mark in (marks or {}).items()):
                return False
            if any(view.rules.get(alias) != value for alias, value in rules.items()):
                return False
            opened = (subject.job,) if subject.job else ()
            cards, jobs = self._within(choice, view.cards, self._jobs(choice, opened), marks=marks)
        except SETUP_ERRORS:
            return False  # A repository was registered again or moved, or its project is gone.
        readings = _readings(view)
        now = subjects(
            _fresh_cards(readings, cards), _observed_jobs(view, jobs), choice, datetime.now(UTC)
        )
        mark = _mark(subject)
        return any(_stands(mark, item) and _answered(readings, item) for item in now)

    def respond(self, body: bytes, *, runs: bool) -> CheckPanel:
        try:
            request = REQUEST.validate_json(body)
        except ValidationError:
            raise ConfigError("Choose how often to check and at least one thing.") from None
        preference = ask.preference()
        choice, problem = _assistant(preference)
        agreed = None
        if isinstance(request, SaveCheck):
            if self._repo:
                raise ConfigError("Open WADE across all repositories to change this check.")
            change = request.change
            enabled = change.every if "every" in change.model_fields_set else request.expected.every
            approved = request.assistant

            def verify() -> None:
                if not choice:
                    raise ConfigError(problem)
                if approved != choice or ask.preference() != preference:
                    raise ConfigError("Your assistant changed. Open Check again and retry.")

            agreed = _choose(
                change, expected=request.expected, verify=verify if enabled is not None else None
            )
            self._note = ""
        elif isinstance(request, RunCheck):
            if not runs:
                raise ConfigError("Run wade ui online in your own terminal to check now.")
            if request.assistant != choice:
                raise ConfigError("Your assistant changed. Open Check again and retry.")
            if request.scope is None:
                raise ConfigError("Reopen Check to see which repositories it can read.")
            self.run(
                asked=True,
                expected=request.choice,
                expected_assistant=request.assistant,
                expected_scope=request.scope,
            )
        saved = agreed or _load().choice
        selected = None
        with suppress(*SETUP_ERRORS):
            selected = self._scope_mark(self._coverage(saved))
        return CheckPanel(
            choice=saved,
            status=self.status(),
            tool=choice.tool if choice else None,
            assistant=ask.describe(choice) if choice else "",
            assistant_choice=choice,
            scope=selected,
            problem=problem,
            schedule_here=self._repo is None,
            desktop=desktop.supported() and page_settings.load().notify,
        )
