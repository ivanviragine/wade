"""Deterministic attention and reporting from the same observed work."""

from __future__ import annotations

import shlex
from collections import Counter
from datetime import date

from wade.config.status import EVENT_STAGE, destination, meaning
from wade.models.activity import Evidence
from wade.models.config import ProviderID, StatusEvent, Tracker
from wade.models.daily import (
    Action,
    ActionKind,
    Daily,
    LocalWork,
    PullFact,
    ReportLine,
    Standup,
    TaskFact,
    Work,
)


def task_name(task: TaskFact) -> str:
    label = task.custom_id or task.key.task_id
    if task.key.provider == ProviderID.GITHUB:
        return f"#{label}"
    return label


def subject(work: Work) -> str:
    if work.task:
        return f"{task_name(work.task)} · {work.task.title}"
    if work.pulls:
        pull = work.pulls[0]
        return f"PR #{pull.key.number}" + (f" · {pull.title}" if pull.title else "")
    if work.local:
        if not work.local[0].location.branch and any(e.dale for e in work.commits):
            return "Historical commits"
        return work.local[0].location.branch or "detached checkout"
    return "Unlinked commits"


def _changed(work: Work) -> bool:
    return any(bool(row.snapshot and row.snapshot.changes) for row in work.local)


def ended_earlier(view: Daily) -> set[int]:
    """Keep finished PRs in history unless there is still work or evidence for this day."""
    attention = {action.work_index for action in view.attention}
    earlier = set()
    for index, work in enumerate(view.work):
        if (
            index in attention
            or not work.pulls
            or work.commits
            or (work.task and not work.task.closed)
        ):
            continue
        if any(
            row.checkpoint
            or row.events
            or (
                row.delivery
                and (
                    row.delivery.phase != "published"
                    or (
                        row.delivery.checked_at
                        and row.delivery.checked_at.astimezone().date() == view.date
                    )
                )
            )
            for row in work.local
        ):
            continue
        if all(
            pull.state in ("merged", "closed")
            and (ended := pull.merged_at or pull.closed_at)
            and ended.astimezone().date() < view.date
            and all(r.submitted_at.astimezone().date() < view.date for r in pull.reviews)
            and all(s.at.astimezone().date() < view.date for s in pull.signals)
            for pull in work.pulls
        ):
            earlier.add(index)
    return earlier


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


def task_stage(task: TaskFact, tracker: Tracker) -> str | None:
    selected = task.selected_status
    return "todo" if selected is None else meaning(tracker, selected)


def transition(task: TaskFact, tracker: Tracker, event: StatusEvent) -> str | None:
    if task.closed or task.blocked is not False:
        return None
    if (
        tracker.status_rules
        and tracker.name == ProviderID.CLICKUP
        and (task.list_id != tracker.settings["list_id"])
    ):
        return None
    status = destination(tracker, event)
    if not status:
        return None
    current = task_stage(task, tracker)
    if tracker.status_board:
        if event == "merged":
            # An issue may still be open when somebody finished its board card.
            return None if current == "blocked" else status
        if not task.board or not task.board.writable or not task.board.option(status):
            return None
    if task.selected_status and task.selected_status.casefold() == status.casefold():
        return None
    if current in (None, "blocked", "done"):
        return None
    if (event == "started" and current != "todo") or (event == "draft" and current != "in_review"):
        return None
    if current == EVENT_STAGE[event]:
        return None
    return status


def status_event(work: Work, tracker: Tracker) -> tuple[str, StatusEvent | None]:
    """Route the action to the registration which can verify the evidence again."""
    task = work.task
    none = work.project, None
    if not task or work.uncertain:
        return none
    runs = [row for row in work.local if row.delivery]
    if work.pulls:
        if len(work.pulls) != 1:
            return none
        pull = work.pulls[0]
        if pull.state == "merged":
            if not runs and len(work.local) == 1:
                local = work.local[0]
                # An explicit link predating the merge is a reason to ask
                # whether it delivered the task. A reference alone is not.
                if (
                    local.linked_at
                    and pull.merged_at
                    and pull.merged_at >= local.linked_at
                    and local.pr == pull.key
                    and pull.node_id
                    and not _changed(work)
                ):
                    return local.project, "merged"
                return none
            run = runs[0].delivery if len(runs) == 1 else None
            if (
                pull.merged_at
                and run
                and run.matches_pr(pull)
                and run.covers_task
                and run.phase == "published"
                and not _changed(work)
            ):
                return runs[0].project, "merged"
            return none
        source = next((row.project for row in work.local if row.pr == pull.key), None)
        if not source or pull.state == "closed":
            return none
        if pull.state == "ready":
            return source, "ready"
        if pull.state == "draft" and task_stage(task, tracker) == "in_review":
            return source, "draft"
    if task_stage(task, tracker) == "todo":
        for row in work.local:
            if (
                (row.started_at and not row.delivery and row.snapshot)
                or (row.delivery and row.delivery.started and row.delivery.phase != "published")
                or (row.snapshot and row.snapshot.changes)
                or any(after_link(row, event) for event in work.commits)
                or any(e.kind == "edit" for e in row.events)
            ):
                return row.project, "started"
    return none


def status_reason(work: Work, event: StatusEvent) -> str:
    if event != "started":
        pull = work.pulls[0]
        return f"PR #{pull.key.number} is {pull.state} for {pull.base}"
    if any(row.started_at for row in work.local):
        return "You started this task in the linked checkout"
    return "Work started in the linked checkout"


def command(project: str, task: TaskFact, status: str, pr: int | None = None) -> str:
    name = task.custom_id or task.key.task_id
    args = ["wade", "task", "update"]
    opts = ["--repo", project, "--status", status]
    if pr is not None:
        opts.extend(["--pr", str(pr)])
    return shlex.join(args + ([*opts, "--", name] if name.startswith("-") else [name, *opts]))


def local_feedback(work: Work) -> tuple[str, ...]:
    """Surface unposted findings only for an observed, matching PR revision."""
    if work.uncertain:
        return ()
    notes = []
    for pull in work.pulls:
        if pull.state not in ("ready", "draft"):
            continue
        for row in work.local:
            saved = row.delivery
            if saved and saved.local_findings and saved.reviewed(pull):
                repo = work.command_repositories.get(row.project, row.project)
                args = ["wade", "feedback", "--repo", repo, "--pr", str(pull.key.number)]
                notes.append(f"Review local findings · {shlex.join(args)}")
                break
    return tuple(notes)


def actions(groups: tuple[Work, ...], day: date) -> tuple[Action, ...]:
    """One primary reason per group. Blocked items stay visible below the choices."""
    ranked = []
    for index, work in enumerate(groups):
        task = work.task
        available = task is not None and not task.closed and task.assigned is not False
        blocked = bool(available and task and task.blocked)
        reasons: list[tuple[int, str, ActionKind]] = [
            (1, note, "feedback") for note in local_feedback(work)
        ]
        for p in work.pulls:
            if p.state not in ("draft", "ready"):
                continue
            if p.requested and p.state == "ready":
                reasons.append((2, f"Your review was requested on PR #{p.key.number}", "review"))
            elif p.team_requested and p.state == "ready":
                reasons.append((2, f"Your team was asked to review PR #{p.key.number}", "review"))
            elif p.follow_up and p.state == "ready":
                reasons.append((2, f"PR #{p.key.number} changed since your review", "review"))
            if p.author and p.checks in ("FAILURE", "ERROR"):
                reasons.append((0, f"Checks failed on PR #{p.key.number}", "checks"))
            if p.author and (p.open_threads or p.decision == "CHANGES_REQUESTED" or p.rejected):
                reasons.append((1, f"Review feedback on PR #{p.key.number}", "feedback"))
        if work.mergeable:
            reasons.append((2, f"PR #{work.pulls[0].key.number} is ready to merge", "merge"))
        if work.waiting_for:
            reasons.append((6, "Waiting for review from " + ", ".join(work.waiting_for), "waiting"))
        if work.uncertain and not reasons:
            reasons.append((1, "Check the task or PR link before continuing", "link"))
        if blocked:
            reasons.append((0, "Blocked by task status or prerequisites", "blocked"))
        elif available and task and task.blocked is None:
            reasons.append((3, "Check unresolved prerequisites", "prerequisites"))
        if available and task and task.due and task.due <= day:
            reasons.append((1, f"Due {task.due}", "due"))
        if work.follow_ups and not work.suggestion:
            reasons.append((3, "Review a follow-up", "follow_up"))
        if work.suggestion and task:
            verb = (
                "Automatic move pending" if work.status_mode == "automatic" else "Consider moving"
            )
            reasons.append((3, f"{verb} from {task.current_status} to {work.suggestion}", "status"))
        for row in work.local:
            if row.delivery and row.delivery.phase in ("parked", "decision"):
                reasons.append(
                    (1, f"Resume {row.delivery.recipe} · {row.delivery.phase}", "continue")
                )
            elif row.checkpoint and not row.delivery:
                note = row.checkpoint.next_action or "parked checkout"
                reasons.append((4, f"Resume · {note}", "resume"))
        if _changed(work):
            text = "Continue changed files" if task else "Uncommitted changes without a task"
            reasons.append((5, text, "changes"))
        if available and task and not work.waiting_for:
            reasons.append((6, "Urgent task" if task.priority == 1 else "Open task", "task"))
        if not reasons:
            continue
        rank, reason, kind = min(reasons)
        for row in work.local:
            if row.delivery and row.delivery.question_action:
                reason += " · " + row.delivery.question_action
        if work.waiting_for:
            if rank == 6:
                blocked = True
            else:
                reason += " · Waiting for review from " + ", ".join(work.waiting_for)
        if (
            work.suggestion
            and task
            and not reason.startswith(("Consider moving", "Automatic move"))
        ):
            reason += f" · {task.current_status} → {work.suggestion}"
        if len(work.pulls) == 1:
            p = work.pulls[0]
            if p.state == "merged":
                reason += f" · PR #{p.key.number} merged into {p.base}"
            elif work.suggestion and f"PR #{p.key.number}" not in reason:
                reason += f" · PR #{p.key.number} {p.state}"
        action = Action(
            work_index=index,
            rank=rank,
            command=work.command,
            follow_ups=work.follow_ups,
            project=work.project,
            projects=work.projects,
            subject=subject(work),
            reason=reason,
            kind=kind,
            task=task.key if task else None,
            pr=work.pulls[0].key if len(work.pulls) == 1 else None,
            actionable=not blocked,
            unverified_prerequisites=bool(available and task and task.blocked is None),
            # A task estimate covers implementation. Keep review, follow-up and
            # tracker work visible without budgeting the original delivery again.
            estimate_minutes=task.estimate_minutes
            if (
                task
                and available
                and task.blocked is False
                and not work.uncertain
                and not work.waiting_for
                and not any(p.requested or p.state in ("ready", "merged") for p in work.pulls)
            )
            else None,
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


def history_text(row: LocalWork) -> str:
    """Describe imported observations without inferring authorship or live PR state."""
    activities: Counter[str] = Counter()
    for event in row.events:
        if not event.dale:
            continue
        kind = event.dale.kind.replace("-", " ").replace("pr ", "PR ").replace("ci ", "CI ")
        if event.dale.outcome:
            kind += " " + event.dale.outcome
        if event.pr:
            kind += f" (#{event.pr})"
        activities[kind] += 1
    return ", ".join(
        f"{name} ({count})" if count > 1 else name for name, count in activities.items()
    )


def _pr_summary(pull: PullFact) -> str:
    if pull.state not in ("draft", "ready"):
        return pull.state
    parts = ["ready for review" if pull.state == "ready" else "draft"]
    if pull.checks in ("FAILURE", "ERROR"):
        parts.append("CI failed")
    if pull.decision == "CHANGES_REQUESTED" or pull.rejected:
        parts.append("changes requested")
    return " · ".join(parts)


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
                ref = f"https://{pull.key.repository}/commit/{sha}" if pull else sha[:10]
                refs.append(f"DALE · {ref}" if event.dale else ref)
        for row in work.local:
            delivery = row.delivery
            if (
                delivery
                and delivery.checked_at
                and delivery.checked_at.astimezone().date() == view.date
            ):
                parts.append("Last local check " + ("passed" if delivery.passed else "failed"))
                refs.append(f"{row.project} · {delivery.recipe}")
            location = row.location
            branch = location.branch or "detached"
            dirty = len(row.snapshot.changes) if row.snapshot and view.date == date.today() else 0
            edits = {path for e in row.events if e.kind == "edit" for path in e.paths}
            evidence = []
            if prior := history_text(row):
                evidence.append("DALE · " + prior)
                refs.append(f"{row.project} · {branch} · DALE")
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
                state = ""
                if work.task and not work.task.closed:
                    state = f" · task still {work.task.current_status}"
                parts.append(f"PR #{number} merged into {pull.base}{state}")
                refs.append(pull.url)
            elif pull.author and pull.created_at.astimezone().date() == view.date:
                parts.append(f"Opened PR #{number} for {pull.base} · now {_pr_summary(pull)}")
                refs.append(pull.url)
            elif pull.author and any(
                row.delivery
                and row.delivery.matches_pr(pull)
                and row.delivery.delivered
                and row.delivery.delivered.astimezone().date() == view.date
                for row in work.local
            ):
                parts.append(f"Updated PR #{number} for {pull.base} · now {_pr_summary(pull)}")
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
            if not label and len(work.pulls) == 1 and work.pulls[0].title:
                label = work.pulls[0].title + " · "
            entries.append(
                ReportLine(text=label + " · ".join(parts), evidence=tuple(dict.fromkeys(refs)))
            )
    return Standup(date=view.date, observed=tuple(entries), plans=plans, coverage=view.coverage)
