"""Collect local evidence first, then join verified provider observations."""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Collection
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from wade.config.status import meaning
from wade.git.activity import worktree_paths
from wade.git.checkout import checkout_locations, is_github_repository, origin_repository, snapshot
from wade.git.repo import GitError
from wade.models.activity import Evidence, Location, Registration
from wade.models.config import ProviderID
from wade.models.continuity import Checkout, PullRequestKey, Recovery, Snapshot, TaskKey
from wade.models.daily import (
    Association,
    Coverage,
    Daily,
    EarlierHandoff,
    LocalWork,
    Part,
    ProjectFacts,
    PullFact,
    TrackerReading,
    Work,
    latest_task_reading,
)
from wade.models.repo_groups import Scope
from wade.providers import daily as provider
from wade.services import (
    activity,
    associations,
    continuity,
    daily_delivery,
    daily_sources,
    personal,
    project_setup,
    repo_groups,
    scope_check,
    status_hints,
)
from wade.services.daily_views import (
    actions,
    after_link,
    command,
    status_event,
    status_reason,
    transition,
)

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
    if (
        not project.provider
        and facts.tracker
        and any(r.mode == "automatic" for r in facts.tracker.status_rules.values())
    ):
        with suppress(*project_setup.SETUP_ERRORS):
            confirmed = project_setup.confirmed_settings(project.root, project.common_dir)
            if confirmed and confirmed.provider == facts.tracker:
                facts.automatic_status = True
                facts.handoff_base = confirmed.project.base_branch
    since = datetime.combine(day, datetime.min.time()).astimezone()
    facts.since = since
    today = day == date.today()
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
            # Historical reports still need the checkout identity for joins.
            # Today's diff cannot replace an earlier day's hook evidence.
            facts.local[name] = LocalWork(
                project=project.alias,
                location=where,
                snapshot=personal.visible_snapshot(live, rules)
                if today
                else Snapshot(checkout=place, changes=()),
            )
            if today:
                activity.reconcile(where, rules, since)
        except _LOCAL_ERRORS:
            facts.gaps.append("worktree or commit history unavailable")
    for saved in continuity.checkpoints(project.common_dir, notices=facts.gaps):
        old = saved.snapshot.checkout
        key = associations.filename(old)
        row = facts.local.get(key, LocalWork(project=project.alias, location=_location(old)))
        facts.local[key] = row.model_copy(update={"checkpoint": saved})
    events: dict[str, list[Evidence]] = defaultdict(list)
    imported: dict[str, list[Evidence]] = defaultdict(list)
    for event in activity.history(project, since, until, notices=facts.gaps):
        if event.source == "dale":
            # Recovered commits share a checkout but may have no historical branch.
            key = associations.filename(event.location.model_copy(update={"head": None}))
            imported[key].append(event)
        elif event.kind in ("edit", "commit", "pr_action"):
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
                facts.local[name] = row.model_copy(
                    update={
                        "linked_at": binding.linked_at,
                        "started_at": binding.started_at,
                        "linked_head": binding.checkout.head,
                    }
                )
    # A merge can switch or remove the checkout. Keep a previously observed
    # link in scope only while its PR still appears on the current page.
    notices = None if rules.tasks or rules.lists else facts.gaps
    for saved_link in associations.saved_links(project.common_dir, notices=notices):
        old = saved_link.checkout
        if not old.branch:
            continue
        # An excluded branch stays private even when origin is repointed.
        if not personal.observes(old, rules):
            facts.hidden.add(old.branch)
            continue
        if not saved_link.task or old.repository != primary.checkout.repository:
            continue
        name = associations.filename(old)
        if name in facts.links:
            continue
        if today and saved_link.pr_node_id and saved_link.pr_head:
            facts.links[name] = saved_link
            facts.historical.add(name)
            facts.local[name] = LocalWork(
                project=project.alias,
                location=_location(old).model_copy(update={"head": saved_link.pr_head}),
                linked_at=saved_link.linked_at,
                linked_head=old.head,
            )
        elif rules.lists or rules.tasks:
            facts.links[name] = saved_link
    daily_delivery.attach(facts, day)
    # Imported history is never a link or a status signal on a later task.
    for name, observations in imported.items():
        facts.local["dale:" + name] = LocalWork(
            project=project.alias, location=observations[-1].location, events=tuple(observations)
        )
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
            # Old deliveries outside both provider pages deliberately skipped a lookup.
            if name not in facts.historical:
                facts.gaps.append(
                    "linked work withheld because task or list eligibility is unverified"
                )


def _share(deadline: float, remaining: int) -> float:
    """Reserve time for later repositories when the caller supplies an overall cap."""
    now = time.monotonic()
    return min(deadline, now + (deadline - now) / remaining)


def _sources(facts: ProjectFacts) -> list[ProviderID]:
    tracker = facts.tracker
    sources = [tracker.name] if tracker else []
    if is_github_repository(facts.primary.repository) and ProviderID.GITHUB not in sources:
        sources.append(ProviderID.GITHUB)
    return sources


def _providers(
    facts: ProjectFacts,
    pages: daily_sources.GitHubPages,
    *,
    day: date,
    offline: bool,
    deadline: float | None,
) -> ProjectFacts:
    tracker = facts.tracker
    sources = _sources(facts)
    if ProviderID.CLICKUP not in sources:
        _check_links(facts)
    for source in sources:
        feed, coverage = daily_sources.refresh(
            facts, source, pages, offline=offline, limit=deadline
        )
        if (
            source == ProviderID.CLICKUP
            and coverage.state == "current"
            and feed
            and facts.recheck
            and any(t.key in facts.recheck for t in feed.tasks)
        ):
            # Only a fresh, filtered task can clear a withheld marker. Rebuild
            # the local view so approval sees the actual checkout on this read.
            try:
                current = _local(facts.project, day)
            except _LOCAL_ERRORS:
                facts.gaps.append("could not refresh local delivery evidence")
            else:
                if (
                    current.tracker == tracker
                    and current.rules == facts.rules
                    and current.primary == facts.primary
                ):
                    facts = current
        facts.sources.append(coverage)
        if feed is not None:
            if source == ProviderID.GITHUB and coverage.state == "current":
                facts.handoff_base = facts.handoff_base or feed.default_branch
            facts.tasks.update((task.key, task) for task in feed.tasks)
            facts.pulls.update((pull.key, pull) for pull in feed.pulls)
        if source == ProviderID.CLICKUP:
            _check_links(facts)
    return facts


def _match(
    facts: ProjectFacts,
    local: LocalWork,
    pinned: PullRequestKey | None,
    requested: PullFact | None = None,
) -> list[PullFact]:
    if requested and _past_work(requested, local):
        # Explicit history lookup belongs to the parked commit. The live
        # checkout and any PR pinned to it belong to the newer task.
        local = local.model_copy(update={"snapshot": None})
        pinned = None
    previous = facts.pulls.get(pinned) if pinned else None
    if previous and (
        previous.branch != local.location.branch
        or previous.head_repository != previous.key.repository
    ):
        return []
    if previous and previous.state in ("draft", "ready"):
        # A verified PR can move ahead or behind the current local commit.
        return [previous]
    # Neither a branch token nor a hook hint is sufficient to claim a PR.
    saved = local.checkpoint
    snapshots = [s for s in (local.snapshot, saved.snapshot if saved else None) if s]
    matches = [
        p
        for p in facts.pulls.values()
        if any(
            s.checkout.repository == p.head_repository == p.key.repository
            and s.checkout.branch == p.branch
            and s.checkout.head == p.head
            for s in snapshots
        )
    ]
    active = [p for p in matches if p.state in ("draft", "ready")]
    if pinned:
        # A missing page does not prove closure. Only an observed terminal PR
        # and a fresh, exact active match can replace a personal association.
        if previous and active and _fresh(facts, ProviderID.GITHUB):
            return active
        return [previous] if previous else []
    return active or matches


def _fresh(facts: ProjectFacts, source: ProviderID) -> bool:
    return any(c.source == source and c.state == "current" for c in facts.sources)


def discover_pr(path: Path, number: int, branch: str | None, *, exact: bool) -> Recovery | None:
    """Refresh one registered project on a PR miss, only for unlinked handoffs."""
    # As in local resume, a sibling can identify a removed checkout by path.
    missing = exact and not path.exists()
    root, common = checkout_locations(Path.cwd() if missing else path)
    selected = path.resolve() if missing else root
    project = personal.registration(common)
    repository = origin_repository(root)
    if not project or not repository:
        return None
    # Most misses have no eligible handoff. Avoid collecting the entire
    # project and reconciling activity just to report an empty lookup.
    key = PullRequestKey(repository=repository, number=number)
    saved = continuity.checkpoints(common)
    if any(item.links.pr == key for item in saved):
        raise continuity.ContinuityError(
            f"PR #{number} is linked to another checkout. Try wade resume --pr {number} "
            "without a path or branch filter."
        )
    places = (s.snapshot.checkout for s in saved if not s.links.pr)
    candidates = {
        associations.filename(place)
        for place in places
        if place.branch
        and place.repository == repository
        and (branch is None or place.branch == branch)
        and (not exact or place.path == selected)
    }
    if not candidates:
        return None
    day = date.today()
    facts = _local(project, day)
    if facts.primary.repository != repository or ProviderID.GITHUB not in _sources(facts):
        return None
    candidates.intersection_update(
        name
        for name, row in facts.local.items()
        if row.checkpoint
        and not row.delivery
        and not row.checkpoint.links.pr
        and row.checkpoint.snapshot.checkout.repository == repository
    )
    if not candidates:
        return None
    deadline = daily_sources.deadline_for(ProviderID.GITHUB, project.root)
    unavailable = (
        f"PR #{number} is unavailable in this project. Check the number or resume by branch."
    )
    try:
        page = provider.github(repository, deadline, requested=number)
    except provider.PullNotFoundError:
        raise continuity.ContinuityError(unavailable) from None
    except daily_sources.PROVIDER_ERRORS:
        raise continuity.ContinuityError(
            f"Could not verify PR #{number} on GitHub. Check the number and access, "
            "or resume by branch."
        ) from None
    facts = _providers(facts, {repository: page}, day=day, offline=False, deadline=None)
    if not _fresh(facts, ProviderID.GITHUB):
        raise continuity.ContinuityError("Could not refresh GitHub. Resume by branch.")
    pull = facts.pulls.get(key)
    if not pull:
        raise continuity.ContinuityError(unavailable)
    # Reuse the same ambiguity, tracker and exclusion checks as status. Never
    # assign another PR or update an unrelated checkout while resolving a miss.
    matches = {
        name: row
        for name, row in facts.local.items()
        if name in candidates and _match(facts, row, None, pull) == [pull]
    }
    if len(matches) > 1:
        raise continuity.ContinuityError("Several checkpoints match. Choose one with --repo PATH.")
    if not matches:
        advice = "Inspect the links with wade status --offline."
        if pull.head_repository == repository and any(
            name in candidates
            and row.snapshot
            and row.location.branch == pull.branch
            and row.location.head != pull.head
            for name, row in facts.local.items()
        ):
            advice = (
                "If the matching branch can fast-forward to the PR tip, update it, "
                "run wade park and retry. Otherwise inspect the links with wade status --offline."
            )
        raise continuity.NoCheckpointError(
            f"PR #{number} is {pull.state}. No unique handoff matches its branch and tip. {advice}"
        )
    facts.local = matches
    # The provider read may have overlapped another terminal parking new work
    # on the same branch. A link belongs only to the handoff we actually saw.
    local = next(iter(facts.local.values()))
    if local.checkpoint not in continuity.checkpoints(common):
        raise continuity.ContinuityError("The parked work changed. Retry resume.")
    if local.checkpoint and local.checkpoint.snapshot.checkout.head != pull.head:
        raise continuity.ContinuityError(
            f"PR #{number} matches the live checkout but differs from the parked commit. "
            "To replace the handoff, run wade park at the PR tip and retry. "
            "Otherwise resume by branch."
        )
    _combine(facts, {}, requested=pull)
    # Status can withhold a conflicting link or encounter a local write
    # failure. Only a successful reread proves the handoff can be recovered.
    try:
        return continuity.resume(path, pr=number, branch=branch, exact_checkout=exact)
    except continuity.NoCheckpointError:
        raise continuity.ContinuityError(
            f"Could not link PR #{number} to the parked checkout. "
            "Use wade status --offline to inspect the links or resume by branch."
        ) from None


def _remember(
    facts: ProjectFacts, local: LocalWork, link: Association | None, pull: PullFact
) -> LocalWork:
    """Remember a verified PR for an explicit branch link or a parked checkout."""
    matched = local.model_copy(update={"pr": pull.key})
    if local.delivery or not _fresh(facts, ProviderID.GITHUB):
        return matched
    saved = local.checkpoint
    if link and link.matches_pr(pull):
        return matched
    historical = _past_work(pull, local, link)
    if not historical and local.snapshot and local.snapshot.checkout.head != pull.head:
        return local
    prior = link.earlier_handoff if link else None
    if prior and (not saved or prior.saved_at != saved.saved_at):
        prior = None
    if saved and (
        saved.snapshot.checkout.head != pull.head
        or (link and link.task and saved.links.pr and saved.links.pr != pull.key)
    ):
        if not link or not link.task:
            return local
        # After a branch switch the task link and the parked checkout
        # must independently agree on the exact replacement commit.
        if not local.snapshot and not (
            saved.snapshot.checkout.head == pull.head == link.checkout.head
        ):
            return local
        # A replacement PR can reuse the exact commit. The existing handoff
        # keeps its PR until the developer parks the current work.
        prior = EarlierHandoff(saved_at=saved.saved_at, pr=saved.links.pr)
    elif saved and saved.links.pr and (not link or link.pr != saved.links.pr):
        return local
    if link and link.task:
        value = link
    elif (
        saved and not saved.links.task and saved.snapshot.checkout.repository == pull.key.repository
    ):
        value = Association(checkout=saved.snapshot.checkout)
    else:
        return matched
    if saved and historical:
        # An explicit lookup can reach outside the recent PR page. Keep
        # that historical PR available for resume without pinning the task.
        handoff = EarlierHandoff(saved_at=saved.saved_at, pr=pull.key)
        after = value.model_copy(update={"earlier_handoff": handoff})
    else:
        after = value.model_copy(
            update={
                "pr": pull.key,
                "pr_node_id": pull.node_id,
                "pr_head": pull.head,
                "pr_base": pull.base,
                "earlier_handoff": prior,
            }
        )
    try:
        associations.replace(link, after)
    except (OSError, ValueError):
        facts.gaps.append("could not remember the PR link. Check local storage and retry status.")
        return local
    if not saved or prior:
        return matched
    updated = saved.model_copy(update={"links": saved.links.model_copy(update={"pr": pull.key})})
    return matched.model_copy(update={"checkpoint": updated})


def _past_work(pull: PullFact, row: LocalWork, link: Association | None = None) -> bool:
    """Keep earlier work on a reused branch out of this task's status."""
    if row.delivery or not row.linked_at or pull.state not in ("merged", "closed"):
        return False
    if pull.branch != row.location.branch or pull.head_repository != pull.key.repository:
        return False
    if pull.state == "closed" and not pull.closed_at:
        # Creation time alone cannot establish when an older PR closed.
        return bool(
            link
            and pull.node_id in link.closed_pr_ids_at_start
            and not (link.pr == pull.key and link.pr_head)
        )
    end = pull.merged_at if pull.state == "merged" else pull.closed_at
    if not end:
        return False
    # GitHub usually reports whole seconds. Keep uncertain ordering visible.
    start = row.linked_at if end.microsecond else row.linked_at.replace(microsecond=0)
    return end < start


def _current_link(
    facts: ProjectFacts, row: LocalWork, link: Association, *, starting: bool
) -> Association:
    """Retire a carried PR only while GitHub can still confirm its identity and end."""
    if not _fresh(facts, ProviderID.GITHUB):
        return link
    current = link
    if starting and link.linked_at:
        # Only the initial start request can observe a PR already closed
        # without a close timestamp. Remember its identity for later status.
        closed = tuple(
            p.node_id
            for p in _match(facts, row, None)
            if p.node_id
            and p.state == "closed"
            and not p.closed_at
            and p.head == link.checkout.head
            and p.created_at < link.linked_at
        )
        if closed:
            current = link.model_copy(update={"closed_pr_ids_at_start": closed})
    old = facts.pulls.get(link.pr) if link.pr else None
    if (
        old
        and old.node_id
        and old.node_id == link.pr_node_id
        and old.branch == link.checkout.branch
        and old.head_repository == link.checkout.repository
        and _past_work(old, row, current)
    ):
        # A later refresh might see only the replacement PR, already merged.
        saved = row.checkpoint
        current = Association(
            checkout=link.checkout,
            task=link.task,
            linked_at=link.linked_at,
            started_at=link.started_at,
            closed_pr_ids_at_start=current.closed_pr_ids_at_start,
            earlier_handoff=EarlierHandoff(saved_at=saved.saved_at, pr=saved.links.pr)
            if saved
            else None,
        )
    if current is link:
        return link
    try:
        associations.replace(link, current)
    except (OSError, ValueError):
        facts.gaps.append("could not refresh the PR link. Check local storage and retry status.")
        return link
    return current


def _related(facts: ProjectFacts, pull: PullFact) -> TaskKey | None:
    if len(pull.tasks) == 1 and pull.tasks[0] in facts.tasks:
        return pull.tasks[0]
    return None


def _in_scope(facts: ProjectFacts, key: TaskKey) -> bool:
    if not facts.tracker or key.provider != facts.tracker.name:
        return False
    try:
        return key == continuity.task_key(facts.primary, facts.tracker, key.task_id)
    except _LOCAL_ERRORS:
        return False


def _combine(
    facts: ProjectFacts,
    groups: dict[TaskKey | PullRequestKey | str, Work],
    *,
    requested: PullFact | None = None,
    starting: Association | None = None,
) -> None:
    alias = facts.project.alias
    used: set[PullRequestKey] = set()
    for name, local in facts.local.items():
        if name.startswith("dale:") and local.location.branch in facts.hidden:
            continue  # A tracker refresh can withhold the source branch after the local read.
        link = facts.links.get(name)
        if name in facts.historical and (not link or link.pr not in facts.pulls):
            continue
        task = link.task if link else None
        stale_link = task is not None and not _in_scope(facts, task.key)
        if stale_link:
            facts.gaps.append("linked task outside current tracker")
            task = None
            if local.checkpoint:
                saved = local.checkpoint
                saved = saved.model_copy(
                    update={"links": saved.links.model_copy(update={"task": None})}
                )
                local = local.model_copy(update={"checkpoint": saved})
        run = local.delivery
        if run and run.pr:
            # A branch, PR number and even the commit can survive a repository
            # replacement. Only the original PR can supply delivery evidence.
            tracked = facts.pulls.get(run.pr)
            matches = [tracked] if tracked and run.matches_pr(tracked) else []
        else:
            if link and task and not run:
                link = _current_link(facts, local, link, starting=link == starting)
            matches = _match(facts, local, link.pr if link else None, requested)
        # An explicit resume can recover a matching handoff from before the
        # task link. That PR remains history on the next status refresh.
        matches = [p for p in matches if p == requested or not _past_work(p, local, link)]
        pull = matches[0] if len(matches) == 1 else None
        ambiguous = len(matches) > 1 or name in facts.conflicts
        if pull:
            if (
                link
                and link.pr == pull.key
                and link.pr_node_id
                and (
                    link.pr_node_id != pull.node_id
                    or (link.pr_base and link.pr_base != pull.base)
                    or (not local.snapshot and link.pr_head != pull.head)
                )
            ):
                ambiguous = True
                current = facts.tasks.get(link.task.key) if link.task else None
                if (
                    current
                    and _fresh(facts, ProviderID.GITHUB)
                    and _fresh(facts, current.key.provider)
                ):
                    with suppress(OSError, ValueError):
                        status_hints.suspend(facts.project.common_dir, current, pull.key.number)
                if link.pr_node_id == pull.node_id and link.pr_base and link.pr_base != pull.base:
                    facts.gaps.append(
                        "PR target changed. Verify it, then unlink and link again before merging."
                    )
            related = _related(facts, pull)
            if (
                task
                and task.key.provider == ProviderID.GITHUB
                and pull.tasks
                and pull.tasks != (task.key,)
            ):
                ambiguous = True
            elif related and not task:
                task = facts.tasks[related]
            if not ambiguous and not stale_link:
                local = _remember(facts, local, link, pull)
        if task:
            latest = facts.tasks.get(task.key)
            if latest:
                task = latest
            else:
                facts.gaps.append("showing last verified task link")
        key: TaskKey | PullRequestKey | str = task.key if task else pull.key if pull else name
        group = groups.setdefault(key, Work(project=alias, task=task))
        if not group.local and not group.pulls:
            group.project = alias
            group.task = task
        group.local.append(local)
        if task and task.key not in facts.tasks:
            saved_task = group.link_tasks.get(alias)
            if saved_task is None or saved_task.observed_at < task.observed_at:
                group.link_tasks[alias] = task
        if task and group.task:
            if task.status != group.task.status or (
                task.board and group.task.board and task.board != group.task.board
            ):
                group.uncertain = True
                facts.gaps.append("conflicting task status across projects")
            if task.observed_at > group.task.observed_at:
                group.task = task
        if stale_link or (task and task.key not in facts.tasks) or (link and link.pr and not pull):
            group.uncertain = True
        if (
            run
            and run.pr
            and (
                not pull
                or pull.key != run.pr
                or pull.base != run.base
                or pull.branch != run.destination_branch
                or pull.head_repository != pull.key.repository
                or (run.head and pull.head != run.head)
            )
        ):
            group.uncertain = True
            facts.gaps.append("delivery PR unavailable or changed")
        if ambiguous:
            group.uncertain = True
            facts.gaps.append("ambiguous task or PR relationship")
        if pull and not ambiguous:
            point = local.snapshot
            if not point and local.checkpoint:
                prior = link.earlier_handoff if link else None
                if not prior or prior.saved_at != local.checkpoint.saved_at:
                    point = local.checkpoint.snapshot
            if point and point.checkout.head != pull.head:
                group.uncertain = True
                facts.gaps.append("local checkout differs from the PR head")
            used.add(pull.key)
            if pull not in group.pulls:
                group.pulls.append(pull)
    for p in facts.pulls.values():
        if p.key in used or not (
            p.author or p.requested or p.team_requested or any(r.by_viewer for r in p.reviews)
        ):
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


def _distinct_pulls(groups: dict[TaskKey | PullRequestKey | str, Work]) -> None:
    """A second clone can see a PR without sharing another clone's local links."""
    linked: dict[PullRequestKey, list[Work]] = defaultdict(list)
    for item in list(groups.values()):
        pulls = {p.key: p for p in item.pulls}
        if len(pulls) != len(item.pulls):
            item.uncertain = True
            item.pulls = list(pulls.values())
        if item.task:
            # Check closing references after every clone has contributed its
            # links. An old PR can still reference a reopened issue.
            row = item.local[0] if len(item.local) == 1 else None
            for key, pull in pulls.items():
                if (
                    row
                    and row.pr != key
                    and key.repository == item.task.key.scope
                    and _past_work(pull, row)
                ):
                    history = groups.setdefault(key, Work(project=item.project))
                    if not history.pulls:
                        history.pulls.append(pull)
                    item.pulls.remove(pull)
                else:
                    linked[key].append(item)
    for key, matches in linked.items():
        if len(matches) == 1:
            if separate := groups.get(key):
                if separate.local:
                    separate.pulls.clear()
                else:
                    del groups[key]
        else:
            # Two conflicting task bindings cannot claim one accomplishment.
            separate = groups.setdefault(key, Work(project=matches[0].project))
            separate.uncertain = True
            for item in matches:
                item.uncertain = True
                for p in item.pulls:
                    if p.key == key and not separate.pulls:
                        separate.pulls.append(p)
                item.pulls = [p for p in item.pulls if p.key != key]


def _split_edits(row: LocalWork, groups: dict[TaskKey | PullRequestKey | str, Work]) -> LocalWork:
    """Keep earlier edits in the day without assigning them to a later task."""
    current = []
    earlier = []
    dirty = {c.path for c in row.snapshot.changes} if row.snapshot else set()
    for e in row.events:
        if e.kind == "commit":
            continue
        if not row.linked_at or e.at >= row.linked_at:
            current.append(e)
        elif e.kind == "edit":
            # A live diff already reports still-changed files under the link.
            paths = tuple(p for p in e.paths if p not in dirty)
            if paths:
                earlier.append(e.model_copy(update={"paths": paths}))
    if earlier:
        history = LocalWork(project=row.project, location=row.location, events=tuple(earlier))
        groups["edits:" + associations.filename(row.location)] = Work(
            project=row.project, local=[history]
        )
    return row.model_copy(update={"events": tuple(current)})


def _assign_activity(
    groups: dict[TaskKey | PullRequestKey | str, Work], projects: list[ProjectFacts]
) -> None:
    """A commit in the checkout's history need not be part of its current task."""
    owners: dict[tuple[str, str], list[Work]] = defaultdict(list)
    repositories = {f.project.common_dir: f.primary.repository for f in projects}
    for work in groups.values():
        for p in work.pulls:
            for member in p.commits:
                owners[(p.key.repository, member)].append(work)
    seen = set()
    for work in list(groups.values()):
        for index, row in enumerate(work.local):
            work.local[index] = _split_edits(row, groups)
            point = row.snapshot or (row.checkpoint.snapshot if row.checkpoint else None)
            repo = point.checkout.repository if point else repositories.get(row.location.common_dir)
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
                elif not matches and not work.pulls and (not work.task or after_link(row, event)):
                    destination = work
                else:
                    destination = groups.setdefault(
                        "history:" + row.project, Work(project=row.project)
                    )
                destination.commits.append(event)


def _drop_empty(groups: dict[TaskKey | PullRequestKey | str, Work]) -> None:
    """A commit made in a checkout that is gone, and that belongs to other work, leaves nothing."""
    for key, work in list(groups.items()):
        if work.task or work.pulls or work.commits or work.uncertain:
            continue
        if not any(
            row.snapshot or row.checkpoint or row.delivery or row.events or row.linked_at or row.pr
            for row in work.local
        ):
            del groups[key]


def _add_open_pulls(
    projects: list[ProjectFacts], groups: dict[TaskKey | PullRequestKey | str, Work]
) -> None:
    """Open PRs that ask nothing of the viewer. They say where the project stands."""
    shown = {pull.key for work in groups.values() for pull in work.pulls}
    for facts in projects:
        for pull in facts.pulls.values():
            if pull.state in ("draft", "ready") and pull.key not in shown:
                groups.setdefault(pull.key, Work(project=facts.project.alias, pulls=[pull]))


def _lists(facts: ProjectFacts, work: Work) -> bool:
    """Whether this repository alone would show the same task."""
    task = facts.tasks.get(work.task.key) if work.task else None
    local = task is not None and task.key.provider == ProviderID.MARKDOWN
    return task is not None and not task.closed and (task.assigned or local)


def _part(facts: ProjectFacts, work: Work) -> Part:
    alias, common = facts.project.alias, facts.project.common_dir
    pulls = tuple(pull.url for pull in work.pulls if pull.key in facts.pulls)
    commits = tuple(i for i, e in enumerate(work.commits) if e.location.common_dir == common)
    task = facts.tasks.get(work.task.key) if work.task else None
    linked = task is None and alias in work.link_tasks
    task = task or work.link_tasks.get(alias)
    return Part(
        lists=task is not None,
        linked=linked,
        task=task if task != work.task else None,
        holds=bool(pulls or commits or any(row.project == alias for row in work.local)),
        pulls=pulls,
        observations={
            pull.url: facts.pulls[pull.key]
            for pull in work.pulls
            if pull.key in facts.pulls and facts.pulls[pull.key] != pull
        },
        commits=commits,
    )


def _mark_unblocked(
    projects: list[ProjectFacts], groups: dict[TaskKey | PullRequestKey | str, Work]
) -> None:
    """Name the merge that finished the last thing a task waited for, whoever merged it."""
    closers = [(key, p) for f in projects for p in f.pulls.values() for key in p.tasks]
    closers += [
        (work.task.key, p)
        for work in groups.values()
        if work.task and not work.uncertain
        for p in work.pulls
    ]
    merges: dict[TaskKey, tuple[datetime, PullFact]] = {}
    for key, pull in closers:
        if pull.merged_at and (key not in merges or merges[key][0] < pull.merged_at):
            merges[key] = (pull.merged_at, pull)
    for work in groups.values():
        task = work.task
        if not task or task.closed or task.blocked is not False:
            continue
        waited = {task.key.model_copy(update={"task_id": i}) for i in task.prerequisites}
        found = [merges[key] for key in waited | set(task.cleared) if key in merges]
        if found:
            work.unblocked = max(found, key=lambda row: row[0])[1]


def start(path: Path, task_id: str) -> Work:
    """Stay in this checkout and use the same status evidence as the daily views."""
    before = datetime.now(UTC)
    link = daily_sources.link(path, task_id, start=True)
    assert link.task
    project = personal.registration(link.checkout.common_dir)
    if project:
        starting = link if link.linked_at and link.linked_at >= before else None
        for work in collect(project.alias, starting=starting).work:
            if (
                work.task
                and work.task.key == link.task.key
                and any(
                    row.location.path == link.checkout.path
                    and row.location.branch == link.checkout.branch
                    for row in work.local
                )
            ):
                return work
    raise personal.PersonalError("Task linked. Check the current checkout with wade status.")


def _handoff(facts: ProjectFacts, base: str, status: str, deadline: float) -> bool:
    """An ordinary PR may automate an open handoff only on the agreed branch."""
    tracker = facts.tracker
    if not tracker or tracker.name != ProviderID.CLICKUP or facts.handoff_base != base:
        return False
    if meaning(tracker, status) == "done":
        return False
    with suppress(ValueError, TimeoutError):
        rows = daily_sources.list_statuses(tracker, timeout=provider.remaining(deadline))
        choices = [row for row in rows if row.name.casefold() == status.casefold()]
        return len(choices) == 1 and (choices[0].type or "").casefold() in (
            "custom",
            "open",
            "active",
        )
    return False


def collect(
    scope: Scope | str | None = None,
    *,
    offline: bool = False,
    starting: Association | None = None,
    day: date | None = None,
    seconds: float | None = None,
    include_declined: bool = False,
    every_open_pull: bool = False,
    first: Collection[str] = (),
    expected_registry: str | None = None,
) -> Daily:
    """Read visible repositories first. Callers can impose an explicit overall deadline."""
    day = day or date.today()
    state, projects = repo_groups.select(scope)
    registered = repo_groups.mark(state.projects)
    if expected_registry is not None and expected_registry != registered:
        raise personal.PersonalError("Your repositories changed. Refresh, then ask again.")
    gaps = {}
    observations = {}
    deadline = time.monotonic() + seconds if seconds is not None else None
    groups: dict[TaskKey | PullRequestKey | str, Work] = {}
    pages: daily_sources.GitHubPages = {}
    preferred = frozenset(first)
    ahead: list[int] = []
    behind: list[int] = []
    for index, project in enumerate(projects):
        (ahead if project.alias in preferred else behind).append(index)
    # Read the selected repositories before spending the budget on unrelated checkouts.
    lanes = (ahead, behind)
    for lane, indices in enumerate(lanes):
        ready = []
        for index in indices:
            project = projects[index]
            try:
                ready.append((index, _local(project, day)))
            except _LOCAL_ERRORS:
                gaps[index] = Coverage(
                    project=project.alias,
                    source="local",
                    state="unavailable",
                    gaps=("check registration and project exclusions",),
                )
        for turn, (index, facts) in enumerate(ready):
            waiting = len(ready) - turn + (lane == 0 and bool(behind))
            observations[index] = _providers(
                facts,
                pages,
                day=day,
                offline=offline,
                deadline=_share(deadline, waiting) if deadline is not None else None,
            )
    coverage = [gaps[index] for index in sorted(gaps)]
    valid = [observations[index] for index in sorted(observations)]
    # The order of the registry decides which repository a shared task belongs to.
    for facts in valid:
        _combine(facts, groups, starting=starting)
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
    _distinct_pulls(groups)
    _assign_activity(groups, valid)
    _drop_empty(groups)
    if every_open_pull:
        _add_open_pulls(valid, groups)
    by_alias = {f.project.alias: f for f in valid}
    having: dict[TaskKey | PullRequestKey, list[str]] = defaultdict(list)
    for alias, facts in by_alias.items():
        for task_key in facts.tasks:
            having[task_key].append(alias)
        for pull_key in facts.pulls:
            having[pull_key].append(alias)
    order = {alias: index for index, alias in enumerate(by_alias)}
    references = {alias: repo_groups.command_repository(scope, alias) for alias in by_alias}
    commit_origins = {f.project.common_dir: alias for alias, f in by_alias.items()}
    for item in groups.values():
        about = [pull.key for pull in item.pulls]
        near = {alias for key in about for alias in having[key]}
        near.update(
            origin
            for commit in item.commits
            if (origin := commit_origins.get(commit.location.common_dir)) is not None
        )
        listing = having[item.task.key] if item.task else []
        own = item.projects
        item.listed = tuple(a for a in listing if a not in own and _lists(by_alias[a], item))
        near.update(item.listed)
        item.also = tuple(sorted(near.difference(own), key=order.__getitem__))
        if item.task:
            item.task_observations = {
                alias: (by_alias[alias].project, by_alias[alias].tasks[item.task.key])
                for alias in listing
            }
            item.task_readings = {
                alias: observed
                for alias, (_, observed) in item.task_observations.items()
                if (observed.closed or observed.assigned is not None)
                and _fresh(by_alias[alias], observed.key.provider)
            }
            reads = {
                alias: observed
                for alias, (_, observed) in item.task_observations.items()
                if alias in item.places
                or (alias in item.task_readings and (observed.closed or observed.assigned is False))
            }
            if reading := latest_task_reading(reads, item.task_readings.values()):
                task_reader, latest = reading
                if latest.observed_at >= item.task.observed_at:
                    item.task_source, item.task = task_reader, latest
        item.parts = {alias: _part(by_alias[alias], item) for alias in item.places}
        item.command_repositories = {alias: references[alias] for alias in item.places}
        item.pull_sources = {
            pull.url: tuple(
                alias for alias in having[pull.key] if by_alias[alias].pulls.get(pull.key) == pull
            )
            for pull in item.pulls
        }
        participants = (*item.places, item.task_source) if item.task_source else item.places
        item.registrations = {alias: by_alias[alias].project for alias in participants}
    _mark_unblocked(valid, groups)
    for item in groups.values():
        if pull := item.unblocked:
            item.unblocked_in = tuple(
                alias
                for alias in having[pull.key]
                if pull.same_merge(by_alias[alias].pulls[pull.key])
            )
            item.pull_sources[pull.url] = tuple(
                alias for alias in item.unblocked_in if by_alias[alias].pulls[pull.key] == pull
            )
        item.waiting_for = daily_delivery.outstanding(item)
        item.mergeable = daily_delivery.mergeable(item)
        task = item.task
        if not task or day != date.today() or item.uncertain or not item.local:
            continue
        try:
            item.follow_ups = tuple(
                reminder.model_copy(update={"project": row.project})
                for row in item.local
                if row.snapshot and (part := item.parts[row.project]).lists
                for reminder in scope_check.reminders(
                    row.snapshot, part.task or task, by_alias[row.project].rules
                )
            )
        except (ValueError, OSError):
            coverage.append(
                Coverage(
                    project=item.project,
                    source="scope",
                    state="unavailable",
                    gaps=("check saved scope suggestions",),
                )
            )
        sources = [by_alias[a] for a in item.projects]
        tracker = sources[0].tracker
        readers = [*sources, by_alias[item.task_source]] if item.task_source else sources
        if not tracker or not all(
            f.tracker
            and f.tracker.status_aliases == tracker.status_aliases
            and f.tracker.status_rules == tracker.status_rules
            and f.tracker.status_board == tracker.status_board
            and _fresh(f, task.key.provider)
            for f in readers
        ):
            continue
        current_pulls = all(
            any(_fresh(f, ProviderID.GITHUB) and f.pulls.get(p.key) == p for f in sources)
            for p in item.pulls
        )
        if not current_pulls:
            continue
        try:
            alias, event = status_event(item, tracker)
            target = transition(task, tracker, event) if event else None
            visible = True
            for source in sources:
                shown = status_hints.observe(
                    source.project.common_dir,
                    task,
                    tracker,
                    target,
                    allow_edits=not item.pulls,
                    pr=item.pr_number,
                )
                if source.project.alias == alias:
                    visible = shown
            if event and target and (visible or include_declined):
                item.suggestion = target
                item.suggestion_project = alias
                item.status_event = event
                item.status_reason = status_reason(item, event)
                item.status_mode = tracker.rule(event).mode
                if item.status_mode == "automatic":
                    managed = [row.delivery for row in item.local if row.delivery]
                    if managed:
                        if len(managed) != 1 or managed[0].pending_moves.get(event) != target:
                            item.status_mode = "suggest"
                    elif (
                        not by_alias[alias].automatic_status
                        or status_hints.used(item, event, target)
                        or (
                            event == "merged"
                            and not _handoff(
                                by_alias[alias],
                                item.pulls[0].base,
                                target,
                                deadline
                                if deadline is not None
                                else daily_sources.deadline_for(
                                    ProviderID.CLICKUP, by_alias[alias].project.root
                                ),
                            )
                        )
                    ):
                        # A link alone cannot establish full task coverage.
                        item.status_mode = "suggest"
                item.command = command(references[alias], task, target, item.pr_number)
        except (ValueError, OSError) as exc:
            coverage.append(
                Coverage(
                    project=item.project,
                    source="status",
                    state="unavailable",
                    gaps=(
                        str(exc)
                        if str(exc).startswith("Ambiguous status")
                        else "check status hints",
                    ),
                )
            )
    work = tuple(groups.values())
    return Daily(
        date=day,
        work=work,
        attention=actions(work, day),
        coverage=tuple(coverage),
        rules={facts.project.alias: facts.rules for facts in valid},
        trackers={
            facts.project.alias: TrackerReading(
                tracker=facts.tracker, origin=facts.primary.repository
            )
            for facts in valid
        },
        registered=registered,
        marks={project.alias: repo_groups.mark([project]) for project in projects},
    )
