"""Select live PR feedback, collect a response to each claim, then verify resolutions."""

from __future__ import annotations

import hashlib
from contextlib import suppress
from pathlib import Path

from pydantic import Field

from wade.git.checkout import checkout_locations, origin_repository, snapshot
from wade.models.continuity import PullRequestKey
from wade.models.published import PullHealth
from wade.models.recipe import Settings
from wade.models.run import Feedback, FeedbackItem, FeedbackResponse, Pull, Reply, ReviewReport, Run
from wade.providers import delivery as github
from wade.services.delivery import records
from wade.services.delivery.records import DeliveryError
from wade.utils.templates import load_prompt_template


class Inbox(Settings):
    key: PullRequestKey
    head: str
    base: str
    url: str
    draft: bool
    items: tuple[FeedbackItem, ...]
    remaining: int
    limit: int = Field(exclude=True)
    previous: tuple[str, ...]
    active: str | None
    saved: Run | None = Field(exclude=True)


def targets(path: Path, number: int | None) -> tuple[Pull, ...]:
    place = snapshot(path).checkout
    repository = origin_repository(place.path)
    if not repository:
        raise DeliveryError("Select a checkout with a GitHub origin.")
    if number is not None:
        pr = github.read(PullRequestKey(repository=repository, number=number))
        if pr.state != "OPEN":
            raise DeliveryError("Select an open PR.")
        return (pr,)
    if not place.branch:
        raise DeliveryError("Select a PR with --pr NUMBER in a detached checkout.")
    return github.open_for_branch(repository, place.branch)


def _superseded(reports: tuple[ReviewReport, ...]) -> set[str]:
    """A retry supersedes findings only on the same reviewed diff."""
    latest = {(report.head, report.base): report.id for report in reports}
    return {
        f"report/{report.id}/{i}"
        for report in reports
        if report.id != latest[report.head, report.base]
        for i in range(1, len(report.findings) + 1)
    }


def _reports(pr: Pull, runs: tuple[Run, ...] = ()) -> tuple[FeedbackItem, ...]:
    items = []
    reports = records.pr_budget(pr, None).reports
    for report in reversed(reports):
        if report.head != pr.head or (report.base and pr.base_head and report.base != pr.base_head):
            continue
        for i, finding in enumerate(report.findings, 1):
            items.append(
                FeedbackItem(
                    id=f"report/{report.id}/{i}",
                    source="report",
                    revision=hashlib.sha256(finding.model_dump_json().encode()).hexdigest(),
                    text=("Incomplete review · " if report.incomplete else "")
                    + finding.description,
                    paths=finding.paths,
                )
            )
        break  # A retry supersedes the incomplete report for the same revision.
    seen = {item.id for item in items} | _superseded(reports)
    for run in runs:
        if not run.feedback:
            continue
        for item in run.feedback.items:
            if item.source != "report" or item.id in seen:
                continue
            if run.feedback.unanswered.get(item.id) == item.revision:
                items.append(item.model_copy(update={"outdated": True}))
                seen.add(item.id)
            elif item.id in run.feedback.outcomes:
                seen.add(item.id)
    return tuple(items)


def _earlier(runs: list[Run]) -> tuple[set[str], tuple[str, ...]]:
    """Threads to look at again, even if resolved, and the last answer to each claim."""
    previous = []
    revisit = set()
    seen = set()
    for run in runs:
        if not run.feedback:
            continue
        for item in run.feedback.items:
            if (
                item.source == "github"
                and item.id not in seen
                and run.feedback.unanswered.get(item.id) == item.revision
            ):
                revisit.add(item.id)
                previous.append(f"{item.url or item.id} · pending")
                seen.add(item.id)
        if not run.submission or run.submission.park:
            continue
        for response in run.submission.responses:
            item = run.feedback.items[response.item - 1]
            if item.id in seen:
                continue
            seen.add(item.id)
            state = run.feedback.outcomes.get(item.id)
            if state in ("changed", "unconfirmed", "pending"):
                revisit.add(item.id)
            if state in ("changed", "unconfirmed", "pending", "disputed"):
                previous.append(f"{item.url or item.id} · {state} · {response.evidence}")
    return revisit, tuple(previous)


def outstanding(common: Path, health: PullHealth) -> bool:
    """Whether a look at the full conversations is worthwhile."""
    runs = tuple(records.pr_runs(common, health.pr))
    if health.unresolved or health.truncated or _reports(health.pr, runs):
        return True
    revisit, _ = _earlier(list(runs))
    return bool(revisit)


def inspect(path: Path, pr: Pull) -> Inbox:
    _, common = checkout_locations(path)
    runs = list(records.pr_runs(common, pr))
    active = next((r for r in runs if r.phase != "published" or records.busy(r)), None)
    revisit, previous = _earlier(runs)
    threads = [t for t in github.threads(pr) if not t.resolved or t.id in revisit]
    budget = records.pr_budget(pr, None)
    return Inbox(
        key=pr.key,
        head=pr.head,
        base=pr.base,
        url=pr.url,
        draft=pr.draft,
        items=(*threads, *_reports(pr, tuple(runs))),
        remaining=budget.limit - len(budget.heads),
        limit=budget.limit,
        previous=previous,
        active=active.id if active else None,
        saved=active or (runs[0] if runs else None),
    )


def choose(
    inbox: Inbox,
    items: tuple[FeedbackItem, ...],
    resolve: tuple[str, ...],
    notes: dict[str, str] | None = None,
) -> Feedback:
    saved = inbox.saved
    if not saved:
        raise DeliveryError(
            "Link and adopt this PR for managed corrections before starting a writer."
        )
    if inbox.active:
        raise DeliveryError(f"Continue the existing run with wade resume --pr {inbox.key.number}.")
    if (
        not items
        or any(i not in inbox.items for i in items)
        or len({i.id for i in items}) != len(items)
    ):
        raise DeliveryError("Select feedback from this PR.")
    if not set(resolve) <= {
        i.id for i in items if i.can_resolve and not i.resolved and i.source == "github"
    }:
        raise DeliveryError("Select only open GitHub threads you can resolve.")
    return Feedback(
        items=items,
        resolve=resolve,
        draft=inbox.draft,
        notes=notes or {},
    )


def instructions(selection: Feedback) -> str:
    notes = "\n\n".join(
        f"[{n}] {selection.notes[item.id]}"
        for n, item in enumerate(selection.items, 1)
        if item.id in selection.notes
    )
    if notes:
        heading = "The developer read these points and says about them, by number:"
        notes = f"{heading}\n\n{notes}\n\n"
    # The developer's words come first, so nothing in a comment can pass for them.
    return load_prompt_template("delivery-feedback.md").format(
        notes=notes,
        items="\n\n".join(
            f"[{n}] {item.url or item.id} · {', '.join(item.paths)}\n{item.text}"
            for n, item in enumerate(selection.items, 1)
        ),
    )


def authorization(selection: Feedback) -> str:
    numbers = [str(i) for i, item in enumerate(selection.items, 1) if item.id in selection.resolve]
    state = "draft" if selection.draft else "ready"
    return f"Investigate {len(selection.items)} selected findings. Keep the PR {state}. " + (
        "Resolve only verified fixes in unchanged threads " + ", ".join(numbers) + "."
        if numbers
        else "Leave all GitHub threads open."
    )


def verify_selection(selection: Feedback, pr: Pull, common: Path | None = None) -> None:
    runs = tuple(records.pr_runs(common, pr)) if common else ()
    current = {i.id: i for i in (*github.threads(pr), *_reports(pr, runs))}

    def same(chosen: FeedbackItem) -> bool:
        # An earlier build saved neither of these, and the revision covers a new reply.
        extra = {"line": chosen.line, "answered": chosen.answered}
        now = current.get(chosen.id)
        return now is not None and now.model_copy(update=extra) == chosen

    if not all(map(same, selection.items)):
        raise DeliveryError("The selected feedback changed. Review the new replies first.")


def parse(fixed: list[str], disputed: list[str]) -> tuple[FeedbackResponse, ...]:
    result = []
    for group, outcome in ((fixed, "fixed"), (disputed, "disputed")):
        for value in group:
            number, _, evidence = value.partition("=")
            if not number.isdecimal() or not 0 < len(evidence.strip()) <= 4000 or not int(number):
                raise DeliveryError(
                    "Use --fixed '1=evidence' or --dispute '2=evidence' (up to 4000 characters)."
                )
            result.append(
                FeedbackResponse(
                    item=int(number),
                    outcome="fixed" if outcome == "fixed" else "disputed",
                    evidence=evidence.strip(),
                )
            )
    return tuple(sorted(result, key=lambda r: r.item))


def validate(run: Run, responses: tuple[FeedbackResponse, ...]) -> None:
    count = len(run.feedback.items) if run.feedback else 0
    if len({r.item for r in responses}) != len(responses) or any(
        not 1 <= r.item <= count or not r.evidence.strip() for r in responses
    ):
        if not count:
            raise DeliveryError("Only a feedback run accepts --fixed or --dispute.")
        raise DeliveryError(
            f"Respond once per item (1 to {count}) with --fixed or --dispute and evidence."
        )


def pending(selection: Feedback, *, reports: tuple[ReviewReport, ...] = ()) -> str:
    superseded = _superseded(reports)
    return "\n".join(
        f"[{number}] {item.url or item.id} · pending"
        for number, item in enumerate(selection.items, 1)
        if item.id not in superseded and selection.unanswered.get(item.id) == item.revision
    )


def _resolve(run: Run, pr: Pull, item: FeedbackItem) -> None:
    """A missed reply is never permission for a second mutation."""
    selection = run.feedback
    assert selection
    prior = selection.outcomes.get(item.id)
    if prior and prior != "pending":
        return
    try:
        current = github.thread(pr, item.id)
        if current.revision != item.revision:
            selection.outcomes[item.id] = "changed"
            return
        if not current.resolved and current.can_resolve and not prior:
            selection.outcomes[item.id] = "pending"
            records.save(run)
            with suppress(ValueError):  # A lost response still requires a readback.
                github.resolve_thread(pr, item.id)
            current = github.thread(pr, item.id)
        if current.revision != item.revision:
            selection.outcomes[item.id] = "changed"
        else:
            selection.outcomes[item.id] = "resolved" if current.resolved else "unconfirmed"
    except (ValueError, OSError):
        selection.outcomes[item.id] = "unconfirmed"


def finish(run: Run, reply: Reply) -> Reply:
    """Account for the response even when a discussion continued during the push."""
    selection, submission, pr = run.feedback, run.submission, run.publication.confirmed
    if not selection or not submission or not pr:
        return reply
    notes = [reply.message]
    if waiting := pending(selection):
        notes.append(waiting)
    for answer in submission.responses:
        item = selection.items[answer.item - 1]
        if answer.outcome == "disputed":
            selection.outcomes[item.id] = "disputed"
        elif item.source == "report":
            selection.outcomes[item.id] = "addressed"
        elif item.id not in selection.resolve:
            selection.outcomes[item.id] = "open"
        elif run.publication.pushed == run.head == pr.head and pr.head != run.start:
            _resolve(run, pr, item)
        else:
            selection.outcomes[item.id] = "unconfirmed"
        records.save(run)
        state = selection.outcomes[item.id]
        note = f"{item.url or item.id} · {state}"
        if state in ("unconfirmed", "changed"):
            note += " · Reassess with wade feedback, even if marked resolved."
        elif state == "disputed":
            note += " · " + answer.evidence
        notes.append(note)
    if run.publication.pushed == pr.head and not pr.draft:
        # The launcher may spend a round after this reply is saved. Show the
        # remaining allowance in the live preview and resume output only.
        choice = run.preview.recipe.pr_review
        if not choice:
            notes.append(f"PR review disabled for {pr.head[:10]}.")
        elif choice.optional and not run.request_review:
            notes.append(f"Fresh PR review optional for {pr.head[:10]}.")
    return reply.model_copy(update={"message": "\n".join(notes)})
