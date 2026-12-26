"""Tips and a summary of an absence, from what Today and the actions already know.

Nothing here asks a tracker or an AI tool. A tip names a fact and opens the page about it, where
every action still checks its target and asks.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from datetime import datetime
from itertools import combinations
from pathlib import PurePosixPath

from wade.models.activity import Exclusions
from wade.models.brief import Away, Brief, Happened, Tip, Visit
from wade.models.cockpit import Card, JobView
from wade.models.daily import PullFact, Work
from wade.models.published import BOT_LOGINS, ReviewSignal
from wade.services import personal
from wade.services.daily_sources import NEWS

# Almost every change touches these, and a tool writes them again.
_GENERATED = ("*.lock", "package-lock.json", "pnpm-lock.yaml", "go.sum")
_BOTS = {BOT_LOGINS["codex"]: "Codex", BOT_LOGINS["coderabbit"]: "CodeRabbit"}
_BOTS[BOT_LOGINS["bugbot"]] = "Bugbot"
_ENDS = {"done": "finished", "failed": "failed", "interrupted": "stopped unexpectedly"}


def _key(*parts: object) -> str:
    return hashlib.sha256("\n".join(map(str, parts)).encode()).hexdigest()[:16]


def _name(work: Work, subject: str) -> str:
    if work.task:
        return work.task.title
    return (work.pulls[0].title or subject) if len(work.pulls) == 1 else subject


def _quoted(card: Card) -> str:
    return f"“{_name(card.work, card.subject)}”"


def _quiet(jobs: Iterable[JobView]) -> Iterator[Tip]:
    for job in jobs:
        if job.quiet:
            yield Tip(
                key=_key("quiet", job.id, job.terminal, int(job.quiet.timestamp())),
                kind="quiet",
                projects=(job.project,),
                title=f"“{job.subject}” may be waiting for you",
                text="The AI tool may have a question.",
                label="Take a look",
                at=job.quiet,
                job=job.id,
            )


def _unblocked(cards: Iterable[Card], now: datetime) -> Iterator[Tip]:
    """A merge finished the last thing that a task waited for."""
    found = []
    for card in cards:
        work = card.work
        merge = work.unblocked
        if not merge or not merge.merged_at or now - merge.merged_at > NEWS:
            continue
        if work.task and card.group == "todo" and work.task.assigned is not False:
            found.append((merge.merged_at, merge, work.task, card))
    for at, merge, task, card in sorted(found, key=lambda row: row[0], reverse=True):
        yield Tip(
            key=_key("unblocked", task.key.model_dump_json(), at),
            kind="unblocked",
            projects=card.work.projects,
            title=f"{_quoted(card)} can start",
            text=f"PR #{merge.key.number} merged, and nothing blocks this task now.",
            label="Open task",
            work=card.key,
        )


def _readable(
    first: Work, second: Work, paths: set[str], rules: dict[str, Exclusions | None]
) -> list[str]:
    """An excluded file stays out of a tip, also when only one of two checkouts excludes it."""
    if not first.registrations or not second.registrations:
        return []
    for alias, project in (first.registrations | second.registrations).items():
        if alias not in rules:
            try:
                rules[alias] = personal.exclusions(project)
            except personal.PersonalError:
                rules[alias] = None
        current = rules[alias]
        if current is None:
            return []
        paths = {path for path in paths if personal.included(path, current)}
    return sorted(paths)


def _overlaps(cards: Iterable[Card], hidden: frozenset[str]) -> Iterator[Tip]:
    """Two open PRs for one branch that change the same files. The second one needs an update."""
    # Each calculation must see newly excluded files, even on a previously loaded page.
    rules: dict[str, Exclusions | None] = {}
    targets: dict[tuple[str, str], dict[int, tuple[Card, PullFact]]] = defaultdict(dict)
    for card in cards:
        for pull in card.work.pulls:
            if pull.state in ("draft", "ready") and pull.paths:
                targets[pull.key.repository, pull.base][pull.key.number] = (card, pull)
    for (repository, base), found in targets.items():
        best: tuple[int, Tip] | None = None
        for pair in combinations(found.values(), 2):
            # The developer's own PR comes first, because that is the one they can change.
            (card, mine), (other, theirs) = sorted(pair, key=lambda row: not row[1].author)
            if not mine.author:
                continue
            both = {
                path
                for path in set(mine.paths) & set(theirs.paths)
                if not any(PurePosixPath(path).match(name) for name in _GENERATED)
            }
            if not both:
                continue
            files = _readable(card.work, other.work, both, rules)
            if not files or (best and best[0] >= len(files)):
                continue
            numbers = sorted((mine.key.number, theirs.key.number))
            key = _key("overlap", repository, base, numbers, files)
            if key in hidden:
                continue
            more = f" and {len(files) - 1} more" if len(files) > 1 else ""
            tip = Tip(
                key=key,
                kind="overlap",
                projects=tuple(dict.fromkeys((*card.work.projects, *other.work.projects))),
                title=f"PR #{mine.key.number} and PR #{theirs.key.number} overlap",
                text=f"Both change {PurePosixPath(files[0]).name}{more} for {base}. "
                "Merge one first, then update the other.",
                label=f"Open PR #{mine.key.number}",
                work=card.key,
            )
            best = (len(files), tip)
        if best:
            yield best[1]


def _cleanups(cards: Iterable[Card]) -> Iterator[Tip]:
    """A merged delivery whose checkout is still here, one tip for each repository."""
    left: dict[str, list[tuple[datetime, Card]]] = defaultdict(list)
    for card in cards:
        waits = any(step.label == "Clean up" and step.state == "waiting" for step in card.steps)
        for pull in card.work.pulls:
            if waits and pull.merged_at:
                left[card.work.project].append((pull.merged_at, card))
    for project, rows in left.items():
        rows.sort(key=lambda row: row[0])
        first, count = rows[0][1], len(rows)
        start = "" if count == 1 else f"Start with {_quoted(first)}. "
        yield Tip(
            # Another finished delivery is worth a new tip. Cleaning one up is not.
            key=_key("cleanup", project, rows[-1][0]),
            kind="cleanup",
            projects=(project,),
            title=f"{_quoted(first)} is done"
            if count == 1
            else f"{count} finished checkouts are still here",
            text=start + "WADE can remove its checkout, and checks first that nothing gets lost.",
            label="Clean up",
            work=first.key,
        )


def tips(
    cards: Sequence[Card], jobs: Sequence[JobView], hidden: frozenset[str], now: datetime
) -> tuple[Tip, ...]:
    busy = {job.work for job in jobs if job.live}
    idle = [card for card in cards if not busy & {card.key, *card.aliases}]
    found = (*_quiet(jobs), *_unblocked(idle, now), *_overlaps(cards, hidden), *_cleanups(idle))
    return tuple(tip for tip in found if tip.key not in hidden)


def _said(pull: PullFact, heard: list[ReviewSignal]) -> tuple[datetime, str, str] | None:
    """The one answer that matters most. A PR gets one line, however much was written."""
    latest = {signal.name: signal for signal in sorted(heard, key=lambda signal: signal.at)}
    for result, kind, text in (
        ("changes requested", "changes", "asked for changes"),
        ("failed", "failed", "could not finish the review"),
        ("approved", "approved", "approved it"),
        ("clean", "approved", "found nothing to fix"),
        ("commented", "commented", "commented"),
    ):
        those = [signal for signal in latest.values() if signal.result == result]
        if those:
            names = " and ".join(
                _BOTS.get(signal.name, signal.name) if signal.bot else signal.name
                for signal in those[-2:]
            )
            return those[-1].at, kind, f"{names} {text} on PR #{pull.key.number}"
    return None


def _pull(pull: PullFact, left: datetime, back: datetime) -> tuple[datetime, str, str] | None:
    number = f"PR #{pull.key.number}"
    if pull.merged_at:
        if left < pull.merged_at <= back:
            return pull.merged_at, "merged", f"{number} merged into {pull.base}"
    elif pull.closed_at:
        if left < pull.closed_at <= back:
            return pull.closed_at, "closed", f"{number} closed without a merge"
    elif pull.author:
        return _said(
            pull,
            [
                signal
                for signal in pull.signals
                # A team's name repeats the answer of its member.
                if left < signal.at <= back
                and signal.name != (pull.opened_by or "").lower()
                and "/" not in signal.name
            ],
        )
    elif left < pull.created_at <= back:
        who = pull.opened_by or "Someone"
        asks = " and asks for your review" if pull.requested else ""
        return pull.created_at, "opened", f"{who} opened {number}{asks}"
    return None


def events(
    cards: Iterable[Card], jobs: Iterable[JobView], left: datetime, back: datetime
) -> tuple[Happened, ...]:
    """Everything with a time of its own. Whatever came after the return shows by itself."""
    found = []
    for card in cards:
        rows = [row for pull in card.work.pulls if (row := _pull(pull, left, back))]
        merge = card.work.unblocked
        if merge and merge.merged_at and left < merge.merged_at <= back and card.group == "todo":
            text = f"Nothing blocks it since PR #{merge.key.number} merged"
            rows.append((merge.merged_at, "unblocked", text))
        for at, kind, text in rows:
            found.append(
                Happened.model_validate(
                    {
                        "kind": kind,
                        "at": at,
                        "projects": card.work.projects,
                        "title": _name(card.work, card.subject),
                        "text": text,
                        "work": card.key,
                    }
                )
            )
    for job in jobs:
        how = _ENDS.get(job.state)
        if job.live or not how or not left < job.updated <= back:
            continue
        paused = job.state == "done" and job.unfinished
        kind = "paused" if paused else "finished" if job.state == "done" else "failed"
        found.append(
            Happened(
                kind=kind,
                at=job.updated,
                projects=(job.project,),
                title=job.subject,
                text=f"{job.label} {'paused' if paused else how}",
                job=job.id,
            )
        )
    return tuple(sorted(found, key=lambda event: event.at, reverse=True))


def brief(
    cards: Sequence[Card],
    jobs: Sequence[JobView],
    *,
    hidden: frozenset[str],
    absence: Visit | None,
    now: datetime,
) -> Brief:
    away = None
    if absence and absence.left and absence.back:
        happened = tuple(
            event
            for event in events(cards, jobs, absence.left, absence.back)
            if not any(project in absence.read_projects for project in event.projects)
        )
        if happened:
            away = Away(left=absence.left, events=happened)
    return Brief(tips=tips(cards, jobs, hidden, now), away=away)
