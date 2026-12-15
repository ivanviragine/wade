"""Collect local evidence first, then join verified provider observations."""

from __future__ import annotations

import time
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

from wade.git.activity import worktree_paths
from wade.git.checkout import snapshot
from wade.git.repo import GitError
from wade.models.activity import Evidence, Location, Registration
from wade.models.config import ProviderID
from wade.models.continuity import Checkout, PullRequestKey, TaskKey
from wade.models.daily import Association, Coverage, Daily, LocalWork, ProjectFacts, PullFact, Work
from wade.services import activity, associations, continuity, daily_sources, personal
from wade.services.daily_views import actions, suggestion

_LOCAL_ERRORS = (ValueError, OSError, GitError)


def _location(place: Checkout) -> Location:
    return Location(
        common_dir=place.common_dir, path=place.path, branch=place.branch, head=place.head
    )


def _local(project: Registration, day: date) -> ProjectFacts:
    """Never transfer a checkout or its edits between clones sharing an origin."""
    rules = personal.exclusions(project)
    paths = worktree_paths(project.root, project.common_dir)
    primary = snapshot(project.root)
    facts = ProjectFacts(project=project, rules=rules, primary=primary.checkout, tracker=None)
    try:
        facts.tracker = personal.tracker(project)
    except _LOCAL_ERRORS:
        facts.gaps.append("tracker settings unavailable")
    since = datetime.combine(day, datetime.min.time()).astimezone()
    until = datetime.combine(day + timedelta(days=1), datetime.min.time()).astimezone() - timedelta(
        microseconds=1
    )
    for root in paths:
        try:
            live = primary if root == project.root else snapshot(root)
            place = live.checkout
            if place.path != root or place.common_dir != project.common_dir:
                raise personal.PersonalError("Checkout moved.")
            if not personal.observes(place, rules):
                if place.branch:
                    facts.hidden.add(place.branch)
                facts.gaps.append("work withheld under exclusions")
                continue
            name = associations.filename(place)
            where = _location(place)
            facts.local[name] = LocalWork(
                project=project.alias,
                location=where,
                snapshot=personal.visible_snapshot(live, rules),
            )
            if day == date.today():
                activity.reconcile(where, rules, since)
        except _LOCAL_ERRORS:
            facts.gaps.append("worktree or commit history unavailable")
    for saved in continuity.checkpoints(project.common_dir, notices=facts.gaps):
        old = saved.snapshot.checkout
        key = associations.filename(old)
        row = facts.local.get(key, LocalWork(project=project.alias, location=_location(old)))
        facts.local[key] = row.model_copy(update={"checkpoint": saved})
    events: dict[str, list[Evidence]] = defaultdict(list)
    for event in activity.history(project, since, until, notices=facts.gaps):
        if event.kind in ("edit", "commit", "pr_action"):
            events[associations.filename(event.location)].append(event)
    for key, entries in events.items():
        row = facts.local.get(key, LocalWork(project=project.alias, location=entries[-1].location))
        facts.local[key] = row.model_copy(update={"events": tuple(entries)})
    for name, row in facts.local.items():
        try:
            binding = associations.read(row.location)
        except associations.AssociationError:
            facts.gaps.append("unreadable local link")
            continue
        if binding and binding.checkout.repository == primary.checkout.repository:
            facts.links[name] = binding
            if binding.task:
                facts.local[name] = row.model_copy(update={"linked_at": binding.task.observed_at})
    return facts


def _check_links(facts: ProjectFacts) -> None:
    """A previously allowed ClickUp task may have moved to a private list."""
    for name, link in facts.links.items():
        task = link.task
        if not task or task.key.provider != ProviderID.CLICKUP or task.key in facts.tasks:
            continue
        if facts.rules.lists or facts.rules.tasks:
            facts.local.pop(name, None)
            if link.checkout.branch:
                facts.hidden.add(link.checkout.branch)
            facts.gaps.append("some linked work withheld under exclusions")


def _providers(facts: ProjectFacts, *, offline: bool, deadline: float) -> None:
    tracker = facts.tracker
    sources = [tracker.name] if tracker else []
    if (facts.primary.repository or "").startswith(
        "github.com/"
    ) and ProviderID.GITHUB not in sources:
        sources.append(ProviderID.GITHUB)
    if ProviderID.CLICKUP not in sources:
        _check_links(facts)
    for source in sources:
        feed, coverage = daily_sources.refresh(
            facts.project,
            tracker,
            facts.primary,
            source,
            facts.rules,
            facts.links,
            facts.hidden,
            offline=offline,
            deadline=deadline,
        )
        facts.sources.append(coverage)
        if feed is not None:
            facts.tasks.update((task.key, task) for task in feed.tasks)
            facts.pulls.update((pull.key, pull) for pull in feed.pulls)
        if source == ProviderID.CLICKUP:
            _check_links(facts)


def _match(facts: ProjectFacts, local: LocalWork) -> list[PullFact]:
    # Neither a branch token nor a hook hint is sufficient to claim a PR.
    saved = local.checkpoint
    snapshots = [s for s in (local.snapshot, saved.snapshot if saved else None) if s]
    return [
        p
        for p in facts.pulls.values()
        if any(
            s.checkout.repository == p.head_repository == p.key.repository
            and s.checkout.branch == p.branch
            and s.checkout.head == p.head
            for s in snapshots
        )
    ]


def _fresh(facts: ProjectFacts, source: ProviderID) -> bool:
    return any(c.source == source and c.state == "current" for c in facts.sources)


def _remember(
    facts: ProjectFacts, local: LocalWork, link: Association | None, pull: PullFact
) -> LocalWork:
    """Make a taskless checkpoint reachable by PR even during the next outage."""
    saved = local.checkpoint
    if not saved or (link and link.pr) or saved.links.pr or not _fresh(facts, ProviderID.GITHUB):
        return local
    if saved.links.task and not link:
        return local
    if saved.snapshot.checkout.repository != pull.key.repository:
        return local
    value = link or Association(checkout=saved.snapshot.checkout)
    try:
        associations.replace(link, value.model_copy(update={"pr": pull.key}))
    except (OSError, ValueError):
        facts.gaps.append("could not remember a PR for resume")
        return local
    updated = saved.model_copy(update={"links": saved.links.model_copy(update={"pr": pull.key})})
    return local.model_copy(update={"checkpoint": updated})


def _related(facts: ProjectFacts, pull: PullFact) -> TaskKey | None:
    if len(pull.tasks) == 1 and pull.tasks[0] in facts.tasks:
        return pull.tasks[0]
    return None


def _combine(facts: ProjectFacts, groups: dict[TaskKey | PullRequestKey | str, Work]) -> None:
    alias = facts.project.alias
    used: set[PullRequestKey] = set()
    for name, local in facts.local.items():
        link = facts.links.get(name)
        task = link.task if link else None
        matches = _match(facts, local)
        pinned = link.pr if link else None
        if pinned:
            matches = [p for p in matches if p.key == pinned]
        pull = matches[0] if len(matches) == 1 else None
        ambiguous = len(matches) > 1
        if pull:
            related = _related(facts, pull)
            if (
                task
                and task.key.provider == ProviderID.GITHUB
                and pull.tasks
                and (related != task.key)
            ):
                ambiguous = True
            elif related and not task:
                task = facts.tasks[related]
            if not ambiguous:
                local = _remember(facts, local, link, pull)
        if task:
            latest = facts.tasks.get(task.key)
            if latest:
                task = latest
            else:
                facts.gaps.append("showing last verified task link")
        key: TaskKey | PullRequestKey | str = task.key if task else pull.key if pull else name
        group = groups.setdefault(key, Work(project=alias, task=task))
        group.local.append(local)
        if task and task.key not in facts.tasks:
            group.uncertain = True
        if ambiguous:
            group.uncertain = True
            facts.gaps.append("ambiguous task or PR relationship")
        if pull and not ambiguous:
            used.add(pull.key)
            if pull not in group.pulls:
                group.pulls.append(pull)
    for p in facts.pulls.values():
        if p.key in used or not (p.author or p.requested or any(r.by_viewer for r in p.reviews)):
            continue
        related = _related(facts, p)
        group = groups.setdefault(
            related or p.key,
            Work(project=alias, task=facts.tasks.get(related) if related else None),
        )
        if p not in group.pulls:
            group.pulls.append(p)
    for task in facts.tasks.values():
        if not task.closed and (task.assigned or task.key.provider == ProviderID.MARKDOWN):
            groups.setdefault(task.key, Work(project=alias, task=task))


def _assign_commits(groups: dict[TaskKey | PullRequestKey | str, Work]) -> None:
    """A commit in the checkout's history need not be part of its current task."""
    owners: dict[tuple[str, str], list[Work]] = defaultdict(list)
    for work in groups.values():
        for p in work.pulls:
            for member in p.commits:
                owners[(p.key.repository, member)].append(work)
    seen = set()
    for work in list(groups.values()):
        for index, row in enumerate(work.local):
            work.local[index] = row.model_copy(
                update={"events": tuple(e for e in row.events if e.kind != "commit")}
            )
            point = row.snapshot or (row.checkpoint.snapshot if row.checkpoint else None)
            repo = point.checkout.repository if point else None
            for event in row.events:
                sha = event.location.head
                if event.kind != "commit" or not sha:
                    continue
                key = (repo or str(row.location.common_dir), sha)
                if key in seen:
                    continue
                seen.add(key)
                matches = owners.get(key, [])
                if len(matches) == 1:
                    destination = matches[0]
                elif not matches and not work.pulls and (not work.task or sha == row.location.head):
                    destination = work
                else:
                    destination = groups.setdefault(
                        "history:" + row.project, Work(project=row.project)
                    )
                destination.commits.append(event)


def collect(
    alias: str | None = None,
    *,
    offline: bool = False,
    day: date | None = None,
    seconds: float = daily_sources.DEFAULT_SECONDS,
) -> Daily:
    day = day or date.today()
    state = personal.registry()
    projects = (personal.by_alias(alias, state),) if alias is not None else state.projects
    coverage = []
    valid = []
    deadline = time.monotonic() + seconds
    for project in projects:
        try:
            facts = _local(project, day)
            valid.append(facts)
        except _LOCAL_ERRORS:
            coverage.append(
                Coverage(
                    project=project.alias,
                    source="local",
                    state="unavailable",
                    gaps=("check registration and project exclusions",),
                )
            )
    groups: dict[TaskKey | PullRequestKey | str, Work] = {}
    for facts in valid:
        _providers(facts, offline=offline, deadline=deadline)
        _combine(facts, groups)
        if not state.enabled or not facts.project.hooks or not state.installed:
            facts.gaps.append("no hook coverage")
        coverage.append(
            Coverage(
                project=facts.project.alias,
                source="local",
                state="current",
                at=datetime.now(UTC),
                gaps=tuple(dict.fromkeys(facts.gaps)),
            )
        )
        coverage.extend(facts.sources)
    _assign_commits(groups)
    for item in groups.values():
        if item.task and item.task.key.provider == ProviderID.CLICKUP and not item.uncertain:
            project_facts = next(f for f in valid if f.project.alias == item.project)
            if project_facts.tracker and _fresh(project_facts, ProviderID.CLICKUP):
                item.suggestion = suggestion(
                    item, project_facts.tracker, _fresh(project_facts, ProviderID.GITHUB)
                )
    work = tuple(groups.values())
    return Daily(date=day, work=work, attention=actions(work, day), coverage=tuple(coverage))
