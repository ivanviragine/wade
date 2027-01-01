"""One refresh shares the daily view. Fetch delivery history only on demand."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Collection, Iterable
from datetime import UTC, date, datetime, timedelta
from functools import cache
from pathlib import Path

from crossby.ai_tools import account_usage

from wade.git import patches as git_patches
from wade.git.checkout import checkout_locations, origin_repository
from wade.git.repo import changed_files
from wade.models.activity import Exclusions, Registration
from wade.models.cockpit import (
    AccountReading,
    Accounts,
    AccountWindow,
    Card,
    ChangedFile,
    Findings,
    Guide,
    GuideRequest,
    Offer,
    Outcome,
    Overview,
    PastDay,
    Report,
    ReviewEvidence,
    Share,
    Standing,
    StandupReport,
    StandupRequest,
    TokenCount,
    Usage,
    UsageEntry,
)
from wade.models.daily import Action, Daily, LocalWork, Work
from wade.models.outcomes import Execution
from wade.models.published import PullHealth, ReviewStatus
from wade.models.reading import FailedChecks, OpenFolder, Patches, ReadChecks, ReadFile
from wade.models.repo_groups import Scope
from wade.models.run import Attempt, Finding, Pull, Run
from wade.providers import delivery as github
from wade.providers import published
from wade.services import (
    associations,
    availability,
    cockpit_actions,
    daily,
    daily_delivery,
    daily_views,
    editors,
    insights,
    outcomes,
    patches,
    personal,
    receipts,
    repo_groups,
    standing,
    statistics,
    time_planning,
)
from wade.services.account_limits import Readings
from wade.services.delivery import (
    ci,
    coordination,
    feedback,
    merging,
    records,
    steps,
)
from wade.services.project_setup import SETUP_ERRORS

_FILES = 60  # Enough to read on the page. The PR has the rest.
_BACK = 7  # Days to look back for something to report.


def overview(
    repo: str | None, *, offline: bool, quota: str | None, first: Collection[str] = ()
) -> Overview:
    view = daily.collect(repo, offline=offline, every_open_pull=True, first=first)
    earlier = daily_views.ended_earlier(view)
    ranked = {a.work_index: a for a in view.attention if a.work_index is not None}
    # Include observed work without an immediate action after the ranked rows.
    order = dict.fromkeys([*ranked, *range(len(view.work))])
    cards = []
    keys: set[str] = set()
    history = cache(records.history)  # Read each repository once, however many PRs it has.
    for index in order:
        work = view.work[index]
        action = ranked.get(index)
        now = _stand(work, action, ended=index in earlier, history=history)
        shares = set(work.split())
        if action:
            shares.update(alias for alias in work.holders if alias != action.project)
        key, *others = cockpit_actions.addresses(work)
        while key in keys:  # Two rows can describe the same task or detached checkout.
            key = hashlib.sha256(key.encode()).hexdigest()[:16]
        keys.add(key)
        cards.append(
            Card(
                key=key,
                aliases=tuple(others),
                checkouts=tuple(cockpit_actions.checkout_address(row) for row in work.local),
                work=work,
                subject=daily_views.subject(work),
                shares={a: _share(view, work, a, history) for a in work.holders if a in shares},
                **dict(now),
                controls=cockpit_actions.controls(work, offline=offline),
            )
        )
    capacity = (
        time_planning.next_action(view, repo=repo, target=quota, offline=offline).quota
        if quota
        else None
    )
    return Overview(
        day=view.date,
        cards=tuple(cards),
        offline=offline,
        standup=daily_views.standup(view, ()),
        availability=availability.read(view.date, offline=offline),
        quota=capacity,
        refreshed=datetime.now(UTC),
        rules=view.rules,
        trackers=view.trackers,
        registered=view.registered,
        marks=view.marks,
    )


def _stand(
    work: Work, action: Action | None, *, ended: bool, history: Callable[[Path], list[Run]]
) -> Standing:
    stages = standing.track(work, history)
    return Standing(
        action=action,
        group=standing.group(work, action, ended=ended),
        steps=stages,
        headline=steps.headline(stages) if stages else "",
        rank=action.rank + (0 if action.actionable else 10) if action else 99,
        feedback=daily_views.local_feedback(work),
    )


def _share(view: Daily, work: Work, alias: str, history: Callable[[Path], list[Run]]) -> Share:
    """What the whole reading would say if only this repository worked on the task."""
    own = work.only(alias)
    own.waiting_for = daily_delivery.outstanding(own)
    own.mergeable = daily_delivery.mergeable(own) and not any(
        daily_delivery.refused(work, pull) for pull in own.pulls
    )
    found = daily_views.actions((own,), view.date)
    alone = view.model_copy(update={"work": (own,), "attention": found})
    ended = 0 in daily_views.ended_earlier(alone)
    now = _stand(own, found[0] if found else None, ended=ended, history=history)
    return Share(
        **dict(now),
        subject=daily_views.subject(own),
        waiting_for=own.waiting_for,
    )


def standup(view: Overview, repo: str | None, wanted: StandupRequest) -> StandupReport:
    """Scope before grouping. Two repositories can contribute to the same task."""
    fixed = personal.selection(repo).alias if repo else None
    scope = Scope(repo=fixed)
    if repo and wanted.group:
        raise personal.PersonalError("Use this page's repository.")
    if wanted.project is not None:
        if fixed and wanted.project != fixed:
            raise personal.PersonalError("Use this page's repository.")
        selected = _project(view, wanted.project)
        if wanted.mark != repo_groups.mark((selected,)):
            raise personal.PersonalError("Repository changed. Refresh and try again.")
        scope = Scope(repo=selected.alias, project=wanted.group)
    elif wanted.group is not None:
        scope = Scope(project=wanted.group)
    today = view.standup.observed
    if wanted.group or (wanted.project and not fixed):
        local = daily.collect(scope, day=view.day, offline=True)
        if scope.repo and local.marks.get(scope.repo) != wanted.mark:
            raise personal.PersonalError("Repository changed. Refresh and try again.")
        today = daily_views.standup(local, ()).observed
    registered = view.registered if scope.repo is None and scope.project is None else None
    if registered is not None and wanted.registered not in (None, registered):
        raise personal.PersonalError("Your repositories changed. Refresh and try again.")
    days = past_days(
        scope, registered=registered, repo_mark=view.marks.get(scope.repo) if scope.repo else None
    )
    if registered is not None and registered != repo_groups.mark(personal.registry().projects):
        raise personal.PersonalError("Your repositories changed. Refresh and try again.")
    if (alias := scope.repo) and view.marks.get(alias) != repo_groups.mark(
        [personal.selection(alias)]
    ):
        # A project says so by itself. Here a name can stand for another repository meanwhile.
        raise personal.PersonalError(f"{alias} is another repository now. Refresh first.")
    return StandupReport(today=today, days=days)


def past_days(
    scope: Scope | str | None, *, registered: str | None = None, repo_mark: str | None = None
) -> tuple[PastDay, ...]:
    """The last working day with something to report, and any weekend work since.

    The daily reading keeps GitHub's part on this computer, so this asks nobody again.
    """
    found: list[PastDay] = []
    for back in range(1, _BACK + 1):
        day = date.today() - timedelta(days=back)
        report = daily.collect(scope, day=day, offline=True)
        if registered is not None and report.registered != registered:
            raise personal.PersonalError("Your repositories changed. Refresh and try again.")
        if (
            repo_mark is not None
            and isinstance(scope, Scope)
            and scope.repo
            and report.marks.get(scope.repo) != repo_mark
        ):
            raise personal.PersonalError("Repository changed. Refresh and try again.")
        lines = daily_views.standup(report, ()).observed
        if lines:
            found.append(PastDay(day=day, observed=lines))
            if day.weekday() < 5:
                break
    return tuple(reversed(found))


def accounts(readings: Readings) -> Accounts:
    """The same account-wide quota snapshots as `crossby usage`."""
    return Accounts(
        readings=tuple(
            AccountReading(
                tool=account_usage.usage_tool_name(tool),
                tool_id=tool.value,
                status=reading.status,
                observed_at=reading.observed_at,
                plan=reading.plan,
                windows=tuple(
                    AccountWindow.model_validate(w, from_attributes=True) for w in reading.windows
                ),
                paid_cents=sum(p.used_cents for p in reading.paid_usage)
                if reading.paid_usage
                else None,
            )
            for tool, reading in readings
        )
    )


def _usage(attempts: Iterable[Execution]) -> Usage:
    """Count only explicit invocation counters. Session snapshots can overlap."""
    entries = []
    for attempt in attempts:
        if attempt.source == "panel":
            continue  # External panels report their own subtotals in the delivery totals.
        usage = attempt.usage
        entries.append(
            UsageEntry(
                stage=attempt.stage,
                actor=attempt.actor,
                started=attempt.started,
                outcome=attempt.outcome,
                source=attempt.source,
                scope=usage.scope if usage else None,
                input_tokens=usage.input_tokens if usage else None,
                output_tokens=usage.output_tokens if usage else None,
                cached_tokens=usage.cached_tokens if usage else None,
                total_tokens=usage.total_tokens if usage else None,
                premium_requests=usage.premium_requests if usage else None,
                tool_steps=usage.tool_steps if usage else None,
                reported_usd=statistics.price(attempt)
                if usage and usage.scope == "invocation"
                else None,
            )
        )
    calls = [entry for entry in entries if entry.scope == "invocation"]

    def count(values: Iterable[int | None]) -> TokenCount:
        known = [n for n in values if n is not None]
        return TokenCount(tokens=sum(known) if known else None, reported=len(known))

    return Usage(
        entries=tuple(sorted(entries, key=lambda e: e.started, reverse=True)),
        invocations=len(calls),
        sessions=sum(e.scope == "session" for e in entries),
        input=count(e.input_tokens for e in calls),
        output=count(e.output_tokens for e in calls),
        cached=count(e.cached_tokens for e in calls),
        total=count(e.total_tokens for e in calls),
    )


def _project(view: Overview, alias: str) -> Registration:
    """Only a registered source in the current view, never a browser path."""
    if not any(
        source.project == alias and source.source == "local" and source.state == "current"
        for source in view.standup.coverage
    ):
        raise personal.PersonalError("Refresh this repository first.")
    project = personal.by_alias(alias)
    if view.marks.get(alias) != repo_groups.mark([project]):
        raise personal.PersonalError("Repository changed. Refresh this work first.")
    if checkout_locations(project.root) != (project.root, project.common_dir):
        raise personal.PersonalError("Repository moved. Check its registration.")
    return project


def _offers(
    run: Run, health: PullHealth, review: ReviewStatus, blockers: list[str], *, left: bool
) -> tuple[Offer, ...]:
    """Best next action first. Each one still asks and checks again in its own job."""
    if health.pr.state == "MERGED":
        return ("cleanup",) if left else ()
    if health.pr.state != "OPEN":
        return ()
    found: list[Offer] = [] if blockers else ["merge"]
    if review.actions or review.magoo_available:
        found.append("review")
    # New work and feedback come after what can finish this PR.
    more: tuple[Offer, ...] = (
        ("feedback", "work") if feedback.outstanding(run.common, health) else ("work",)
    )
    if health.checks in ci.RED:
        found.insert(0, "ci")
    if health.pr.draft:
        return (*found, *more)
    delivered = (run.trusted or run.preview.target).revision
    stuck = health.merge_state in ("BEHIND", "DIRTY") or health.mergeable == "CONFLICTING"
    if stuck:
        found.insert(0, "update")
    elif health.base_head != delivered:
        found.append("update")
    return (*found, *more)


def _selected(view: Overview, selected: GuideRequest) -> tuple[Registration, Run, Work]:
    project = _project(view, selected.project)
    place, work = next(
        (
            (row.location, card.work)
            for card in view.cards
            for row in card.work.local
            if row.project == project.alias and row.delivery and row.delivery.run_id == selected.run
        ),
        (None, None),
    )
    run = records.load(project.common_dir, selected.run) if place else None
    rules = personal.exclusions(project)
    # An exclusion can be newer than the view on screen.
    if (
        not place
        or not work
        or not run
        or not personal.observes(place, rules)
        or not associations.permitted(run.preview, rules)
    ):
        raise personal.PersonalError("Refresh this work first.")
    return project, run, work


def _reread(work: Work, run: Run, health: PullHealth) -> Work:
    """The same work with what GitHub says now, so that Today and its own page agree."""
    pr = health.pr
    pulls = [
        pull.model_copy(
            update={
                "state": "draft" if pr.draft else "ready",
                "head": pr.head,
                "base_head": health.base_head,
                "checks": health.checks,
                "decision": health.decision,
                "merge_state": health.merge_state,
                "open_threads": None
                if health.truncated and not health.unresolved
                else health.unresolved,
                "signals": health.reviews,
            }
        )
        if pull.key == pr.key
        else pull
        for pull in work.pulls
    ]
    # A review can also have ended on this computer since the page was read.
    local = [
        row.model_copy(update={"delivery": daily_delivery.progress(run)})
        if row.delivery and row.delivery.run_id == run.id
        else row
        for row in work.local
    ]
    now = work.model_copy(update={"pulls": pulls, "local": local})
    now.waiting_for = daily_delivery.outstanding(now)
    now.mergeable = daily_delivery.mergeable(now)
    return now


def open_pr(view: Overview, selected: GuideRequest) -> tuple[Registration, Run, Pull]:
    """The PR this work delivered, as GitHub has it now."""
    project, run, _ = _selected(view, selected)
    if view.offline or run.phase != "published" or not run.pr:
        raise personal.PersonalError("Refresh this work first.")
    # The checkout's origin can change. Read the PR this work delivered, and no other.
    pr = github.read(run.pr)
    if pr.state != "OPEN" or not run.matches_pr(pr):
        raise personal.PersonalError("Refresh this work first.")
    return project, run, pr


def findings(view: Overview, selected: GuideRequest) -> Findings:
    """Every open thread and saved finding on this PR. Reading them starts nothing."""
    return findings_on(*open_pr(view, selected))


def findings_on(project: Registration, run: Run, pr: Pull) -> Findings:
    inbox = feedback.inspect(project.root, pr)
    if not inbox.saved or inbox.saved.id != run.id:
        raise personal.PersonalError("Refresh this work first.")
    ask = coordination.recipients(run.preview.recipe.pr_review)
    return Findings(
        head=inbox.head,
        items=inbox.items,
        previous=inbox.previous,
        reviewers=ask if inbox.remaining > 0 and not inbox.draft else "",
        remaining=inbox.remaining,
    )


def _files(project: Registration, run: Run) -> tuple[tuple[ChangedFile, ...], int]:
    """What this delivery changed, from local Git. An excluded path stays out."""
    if not run.head:
        return (), 0
    rules = personal.exclusions(project)
    base = (run.trusted or run.preview.target).revision
    found = [
        ChangedFile(path=path, added=added, deleted=deleted)
        for path, added, deleted in changed_files(project.root, base, run.head)
        if personal.visible_file(project.root, project.root / path, rules)
    ]
    return tuple(found[:_FILES]), max(0, len(found) - _FILES)


def patch(view: Overview, wanted: ReadFile) -> Patches:
    """One changed file, only from work in this view and only on a path its filters allow."""
    if wanted.run:
        project, run, _ = _selected(view, GuideRequest(project=wanted.project, run=wanted.run))
        if not run.head or not personal.included(wanted.path, personal.exclusions(project)):
            raise personal.PersonalError("Refresh this work first.")
        base = (run.trusted or run.preview.target).revision
        return patches.parse(git_patches.committed(project.root, base, run.head, wanted.path))
    project = _project(view, wanted.project)
    folder = _folder(view, project, wanted.folder)
    if not personal.included(wanted.path, personal.exclusions(project)):
        raise personal.PersonalError("Refresh this work first.")
    return patches.parse(git_patches.working(folder, wanted.path))


def _folder(view: Overview, project: Registration, folder: str | None) -> Path:
    """The browser can only name a checkout that WADE listed itself."""
    for card in view.cards:
        for row in card.work.local:
            place = row.location
            if row.project == project.alias and str(place.path) == folder:
                if personal.visible_worktree(project, place):
                    return place.path
                break
    raise personal.PersonalError("Refresh this work first.")


def listed_checkout(
    view: Overview, alias: str, folder: str, branch: str | None
) -> tuple[Registration, Work, LocalWork]:
    """The work that this view shows in one checkout, if the rules still allow it."""
    project = _project(view, alias)
    for card in view.cards:
        for row in card.work.local:
            place, task = row.location, card.work.task
            if (row.project, str(place.path), place.branch) != (alias, folder, branch):
                continue
            rules = personal.exclusions(project)
            if personal.visible_worktree(project, place) and (
                not task or associations.permitted(task, rules)
            ):
                return project, card.work, row
    raise personal.PersonalError("Refresh this work first.")


def failed_checks(view: Overview, wanted: ReadChecks) -> FailedChecks:
    """Why CI failed on a PR in this view, whoever opened it."""
    project = _project(view, wanted.project)
    repository = origin_repository(project.root)
    keys = [
        pull.key
        for card in view.cards
        for pull in card.work.pulls
        if pull.key.number == wanted.number
        and pull.key.repository == repository
        and (wanted.repository is None or wanted.repository == repository)
        and wanted.project in card.work.seen_by(pull)
    ]
    if view.offline or not keys:
        raise personal.PersonalError("Refresh this work first.")
    health = published.inspect(keys[0])
    found = ci.read(health.pr, health.base_head)
    if origin_repository(project.root) != repository:
        raise personal.PersonalError("The GitHub repository changed. Refresh this work first.")
    return found


def open_folder(view: Overview, wanted: OpenFolder) -> Outcome:
    folder = _folder(view, _project(view, wanted.project), wanted.folder)
    return Outcome(message=editors.open_folder(folder, wanted.editor))


def guide(view: Overview, selected: GuideRequest) -> Guide:
    """Read one delivery's place in its recipe again. Changes nothing here or on GitHub."""
    project, run, work = _selected(view, selected)
    files, more = _files(project, run)
    found = _stages(view, run, work)
    return found.model_copy(
        update={"headline": steps.headline(found.steps), "files": files, "more_files": more}
    )


def _stages(view: Overview, run: Run, work: Work) -> Guide:
    checked = datetime.now(UTC)
    if view.offline or run.phase != "published" or not run.pr:
        stopped = run.phase == "parked" and run.next_action
        return Guide(steps=steps.build(run), notes=(stopped,) if stopped else (), checked=checked)
    try:
        health = published.inspect(run.pr)
        coordination.verify(run, health)
        review = coordination.status(health, run)
        # The merge itself also checks the task and target, which can fetch.
        blockers = merging.blockers(health, review)
        left = health.pr.state == "MERGED" and steps.leftover(run)
        offers = _offers(run, health, review, blockers, left=left)
    except records.DeliveryError as exc:
        # A teammate can push to the PR. The saved stages remain true for this computer.
        return Guide(steps=steps.build(run), notes=(str(exc),), checked=checked)
    except SETUP_ERRORS:
        note = "GitHub did not answer. The stages after the pull request are unknown."
        return Guide(steps=steps.build(run), notes=(note,), pending=True, checked=checked)
    still_open = health.pr.state == "OPEN"
    now = _reread(work, run, health)
    return Guide(
        steps=steps.build(run, health, review, tuple(blockers), left=left),
        offers=offers,
        notes=review.notes,
        state=review.state,
        checks=review.checks,
        decision=review.decision,
        open_threads=review.open_threads,
        pending=still_open and bool(blockers or review.missing),
        checked=checked,
        # After a merge or a close, the page reads everything again instead.
        action=next(iter(daily_views.actions((now,), view.day)), None) if still_open else None,
        waiting_for=now.waiting_for if still_open else (),
        signals=health.reviews,
    )


def report(view: Overview, alias: str, *, mark: str | None = None) -> Report:
    """Scope the history to what the current view shows."""
    project = _project(view, alias)
    current = repo_groups.mark([project])
    if current != view.marks.get(alias) or (mark is not None and current != mark):
        raise personal.PersonalError("Repository changed. Refresh and try again.")
    visible = {
        row.delivery.run_id
        for card in view.cards
        for row in card.work.local
        if row.project == alias and row.delivery
    }
    evidence: dict[str, list[ReviewEvidence]] = {}

    def collect(
        run: str, attempt: Attempt, findings: tuple[Finding, ...], rules: Exclusions
    ) -> None:
        if run not in visible or len(evidence.get(run, [])) >= 20:
            return
        shown = tuple(
            finding.model_copy(update={"description": finding.description[:2000]})
            for finding in findings[:20]
            if all(personal.included(path, rules) for path in finding.paths)
            and not personal.names_excluded(finding.description, rules)
        )
        receipt = attempt.magoo
        number = (
            receipt.run_id
            if receipt and receipt.method_version and receipt.plan.root == str(project.root)
            else None
        )
        if shown or number:
            evidence.setdefault(run, []).append(
                ReviewEvidence(
                    stage=attempt.stage,
                    head=attempt.head,
                    findings=shown,
                    magoo_run=number,
                )
            )

    data = outcomes.collect(
        str(project.root), offline=view.offline, owner_history=True, evidence=collect
    )
    attempts = {a.id: a for a in data.attempts}
    runs = [s for s in data.samples if s.id in visible]
    tasks = receipts.project(data, "task")
    scopes = {
        name: f"scope {i}"
        for i, name in enumerate(sorted({r.task.scope for r in tasks.groups if r.task}), 1)
    }
    return Report(
        project=alias,
        at=data.as_of,
        totals=data.totals,
        insights=insights.project(data, tasks),
        receipts={
            "task": tuple(
                r.model_copy(
                    update={"task": r.task.model_copy(update={"scope": scopes[r.task.scope]})}
                )
                if r.task
                else r
                for r in tasks.groups
            ),
            "pr": receipts.project(data, "pr").groups,
        },
        usage=_usage(attempts.values()),
        run_usage={s.id: _usage(attempts[key] for key in s.attempts) for s in runs},
        reviews={s.id: s.reviews for s in runs},
        evidence={s.id: tuple(evidence.get(s.id, [])) for s in runs},
        gaps=data.gaps,
    )
