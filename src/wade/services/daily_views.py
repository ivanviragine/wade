"""Deterministic attention and reporting from the same observed work."""

from __future__ import annotations

from datetime import date

from wade.models.activity import Evidence
from wade.models.config import ProviderID, Tracker
from wade.models.daily import Action, Daily, LocalWork, ReportLine, Standup, TaskFact, Work


def task_name(task: TaskFact) -> str:
    label = task.custom_id or task.key.task_id
    if task.key.provider == ProviderID.GITHUB:
        return f"#{label}"
    return label


def subject(work: Work) -> str:
    if work.task:
        return f"{task_name(work.task)} · {work.task.title}"
    if work.pulls:
        return f"PR #{work.pulls[0].key.number}"
    if work.local:
        return work.local[0].location.branch or "detached checkout"
    return "Unlinked commits"


def _changed(work: Work) -> bool:
    return any(bool(row.snapshot and row.snapshot.changes) for row in work.local)


def after_link(row: LocalWork, commit: Evidence) -> bool:
    """Git commit times have second precision. Never count the starting commit."""
    if not row.linked_at or commit.location.head == row.linked_head:
        return False
    if row.location.path != commit.location.path or row.location.branch != commit.location.branch:
        return False
    return commit.at >= row.linked_at or (
        commit.at == row.linked_at.replace(microsecond=0)
        and commit.location.head == row.location.head
    )


def suggestion(work: Work, tracker: Tracker, fresh_pr: bool) -> str | None:
    """A proposal only. Refuse to guess when labels or evidence conflict."""
    task = work.task
    if not task or task.closed or task.blocked is not False or work.uncertain:
        return None
    names: dict[str, tuple[str, ...]] = {
        "todo": ("To Do", "Open", "Backlog"),
        "in_progress": ("In Progress",),
        "in_review": ("In Review",),
        "blocked": ("Blocked",),
        "done": ("Done", "Closed"),
    }
    names.update(tracker.status_aliases.items())
    states = [k for k, v in names.items() if task.status.casefold() in {n.casefold() for n in v}]
    if len(states) != 1 or states[0] in ("blocked", "done"):
        return None
    target = None
    if work.pulls:
        if not fresh_pr or len(work.pulls) != 1:
            return None
        pull = work.pulls[0]
        if pull.state in ("closed", "merged"):
            return None
        if pull.state == "ready":
            target = "in_review"
        elif pull.state == "draft" and states[0] == "in_review":
            target = "in_progress"
    if (
        target is None
        and states[0] == "todo"
        and (
            _changed(work)
            or any(after_link(row, event) for row in work.local for event in work.commits)
            or any(e.kind == "edit" for row in work.local for e in row.events)
        )
    ):
        target = "in_progress"
    if target is None or states[0] == target:
        return None
    preferred = names[target][0]
    return (
        preferred
        if sum(
            preferred.casefold() in {s.casefold() for s in options} for options in names.values()
        )
        == 1
        else None
    )


def actions(groups: tuple[Work, ...], day: date) -> tuple[Action, ...]:
    """One primary reason per group. Blocked items stay visible below the choices."""
    ranked = []
    for work in groups:
        task = work.task
        blocked = bool(task and task.blocked and not task.closed)
        reasons: list[tuple[int, str]] = []
        for p in work.pulls:
            if p.state not in ("draft", "ready"):
                continue
            if p.requested and p.state == "ready":
                reasons.append((2, f"Your review was requested on PR #{p.key.number}"))
            if p.author and p.checks in ("FAILURE", "ERROR"):
                reasons.append((0, f"Checks failed on PR #{p.key.number}"))
            if p.author and (p.open_threads or p.decision == "CHANGES_REQUESTED"):
                reasons.append((1, f"Review feedback on PR #{p.key.number}"))
        if work.uncertain and not reasons:
            reasons.append((1, "Check the task or PR link before continuing"))
        if blocked:
            reasons.append((0, "Blocked by task status or prerequisites"))
        elif task and not task.closed and task.blocked is None:
            reasons.append((3, "Check unresolved prerequisites"))
        if task and not task.closed and task.due and task.due <= day:
            reasons.append((1, f"Due {task.due}"))
        if work.suggestion and task:
            reasons.append((3, f"Consider moving from {task.status} to {work.suggestion}"))
        for row in work.local:
            if row.checkpoint:
                reasons.append((4, "Resume · " + (row.checkpoint.next_action or "parked checkout")))
        if _changed(work):
            reasons.append((5, "Continue changed files" if task else "Inspect unlinked changes"))
        if task and not task.closed and task.assigned is not False:
            reasons.append((6, "Urgent task" if task.priority == 1 else "Open task"))
        if not reasons:
            continue
        rank, reason = min(reasons)
        action = Action(
            project=work.project,
            projects=work.projects,
            subject=subject(work),
            reason=reason,
            task=task.key if task else None,
            pr=work.pulls[0].key if len(work.pulls) == 1 else None,
            actionable=not blocked,
        )
        ranked.append(
            (
                (
                    blocked,
                    rank,
                    task.priority if task and task.priority else 99,
                    task.due if task and task.due else date.max,
                    work.project,
                    action.subject,
                ),
                action,
            )
        )
    return tuple(item for _, item in sorted(ranked, key=lambda pair: pair[0]))


def standup(view: Daily, plans: tuple[str, ...]) -> Standup:
    entries = []
    for work in view.work:
        parts = []
        refs = []
        if work.task and work.task.url:
            refs.append(work.task.url)
        if work.commits:
            count = len(work.commits)
            context = f"{work.project} · " if not work.task else ""
            parts.append(f"{context}{count} commit{'s' if count != 1 else ''}")
            for event in work.commits:
                sha = event.location.head or ""
                pull = next((p for p in work.pulls if sha in p.commits), None)
                refs.append(f"https://{pull.key.repository}/commit/{sha}" if pull else sha[:10])
        for row in work.local:
            location = row.location
            branch = location.branch or "detached"
            dirty = len(row.snapshot.changes) if row.snapshot and view.date == date.today() else 0
            edits = {path for e in row.events if e.kind == "edit" for path in e.paths}
            evidence = []
            if dirty:
                evidence.append(f"{dirty} changed path{'s' if dirty != 1 else ''} (working diff)")
            elif edits and not work.commits:
                evidence.append(f"{len(edits)} edited path{'s' if len(edits) != 1 else ''} (hook)")
            if evidence:
                parts.append(f"{row.project} · {branch} · " + ", ".join(evidence))
                if edits or dirty:
                    refs.append(f"{row.project} · {branch}")
        for pull in work.pulls:
            number = pull.key.number
            if pull.author and pull.merged_at and pull.merged_at.astimezone().date() == view.date:
                parts.append(f"PR #{number} merged into {pull.base}")
                refs.append(pull.url)
            elif pull.author and pull.created_at.astimezone().date() == view.date:
                parts.append(f"Opened PR #{number} for {pull.base} · now {pull.state}")
                refs.append(pull.url)
            submitted = [r for r in pull.reviews if r.submitted_at.astimezone().date() == view.date]
            mine = [r for r in submitted if r.by_viewer and not r.automated]
            if mine and not pull.author:
                project = work.project if len(work.projects) == 1 else pull.key.repository
                parts.append(f"Reviewed {project} #{number}")
                refs.extend(r.url for r in mine)
            if pull.author:
                for automated, kind in ((True, "Automated review"), (False, "Incoming review")):
                    incoming = [
                        r for r in submitted if not r.by_viewer and r.automated == automated
                    ]
                    if incoming:
                        parts.append(f"{kind} on #{number}")
                        refs.extend(r.url for r in incoming)
        if parts:
            label = f"{task_name(work.task)} · {work.task.title} · " if work.task else ""
            entries.append(
                ReportLine(text=label + " · ".join(parts), evidence=tuple(dict.fromkeys(refs)))
            )
    return Standup(date=view.date, observed=tuple(entries), plans=plans, coverage=view.coverage)
