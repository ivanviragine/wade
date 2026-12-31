"""Single-controller delivery records, stored outside the writer's checkout."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from collections.abc import Iterator
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.recipe import ReviewChoice, Scaffold
from wade.models.run import (
    Attempt,
    PlanRun,
    PublishedReview,
    Pull,
    ReviewReport,
    ReviewRequest,
    Run,
)
from wade.services import jobs, personal, requirements
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_RUNS = ("delivery", "runs")
_PLANS = ("delivery", "plans")
_REVIEWS = ("delivery", "published")


class DeliveryError(ValueError):
    """An actionable stop without dropping the saved work."""


def load(common: Path, run_id: str) -> Run:
    try:
        raw = safe_state.read_state_file_strict(
            common, _RUNS, run_id + ".json", max_bytes=sys.maxsize
        )
        run = Run.model_validate_json(raw)
    except (safe_state.StateFileError, ValidationError):
        raise DeliveryError(f"Cannot read delivery {run_id}. Check the saved record.") from None
    if run.id != run_id or run.common != common:
        raise DeliveryError("Delivery identity changed. Check the registered checkout.")
    return run


def history(common: Path) -> list[Run]:
    try:
        files = safe_state.list_state_files_strict(common, _RUNS)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return []
        raise DeliveryError("Cannot read delivery history in this checkout.") from exc
    runs = [load(common, name[:-5]) for name in files if name.endswith(".json")]
    return sorted(runs, key=lambda r: r.updated, reverse=True)


def claims_pr(run: Run, pr: Pull) -> bool:
    """A known number awaiting its first readback reserves the run for resume only."""
    return run.matches_pr(pr) or (
        run.phase != "published" and run.pr == pr.key and run.publication.confirmed is None
    )


def pr_runs(common: Path, pr: Pull, saved: list[Run] | None = None) -> Iterator[Run]:
    return (run for run in (history(common) if saved is None else saved) if claims_pr(run, pr))


def require_registered_pr_available(common: Path, pr: Pull) -> None:
    for repository in personal.registry().projects:
        if repository.common_dir != common and any(pr_runs(repository.common_dir, pr)):
            raise DeliveryError("This PR already has a delivery in another registered repository.")


def plan(common: Path, plan_id: str) -> PlanRun | None:
    if not re.fullmatch(r"[a-f0-9]{32}", plan_id):
        raise DeliveryError("Use the plan ID printed by wade plan.")
    try:
        raw = safe_state.read_state_file_strict(
            common, _PLANS, plan_id + ".json", max_bytes=sys.maxsize
        )
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Expected a saved plan")
        texts = data.pop("document_texts", {})
        if not isinstance(texts, dict):
            raise ValueError("Invalid document index")
        result = PlanRun.model_validate(data, context=texts)
    except (safe_state.StateFileError, ValueError) as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
        raise DeliveryError("Cannot read the saved plan. Inspect its checkout.") from None
    if result.id != plan_id or result.common != common:
        raise DeliveryError("The plan belongs to another repository.")
    return result


def plan_stamp(common: Path, plan_id: str) -> tuple[int, int] | None:
    """Changes with every save, which replaces the file."""
    try:
        found = (common / ".wade" / Path(*_PLANS) / (plan_id + ".json")).lstat()
    except OSError:
        return None
    return found.st_ino, found.st_mtime_ns


def plans(common: Path) -> list[PlanRun]:
    try:
        files = safe_state.list_state_files_strict(common, _PLANS)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return []
        raise DeliveryError("Cannot read this repository's saved plans.") from exc
    items = [
        p for f in files if re.fullmatch(r"[a-f0-9]{32}\.json", f) and (p := plan(common, f[:-5]))
    ]
    return sorted(items, key=lambda p: p.updated, reverse=True)


def scaffold(
    history: list[PlanRun], origin: str, key: TaskKey, base: str | None
) -> Scaffold | None:
    """Replanning replaces the proposal, not ownership of an existing draft."""
    for plan in history:
        progress = plan.publication
        if plan.origin == origin and progress and progress.complete:
            for name, draft in progress.drafts.items():
                if progress.created[name] == key and draft.base == base:
                    return draft
    return None


def _encode(run: Run | PlanRun) -> bytes:
    if isinstance(run, PlanRun) and (texts := requirements.texts(run.requirements, run.tasks)):
        # Proposals, accepted tasks and publication progress can refer to the same blob.
        data = run.model_dump(mode="json", context="preview")
        data["document_texts"] = texts
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return run.model_dump_json().encode()


def save(run: Run | PlanRun) -> None:
    run.updated = datetime.now(UTC)
    if run.controller is None:
        run.job = None
    data = _encode(run)
    if not safe_state.atomic_write_state_file(
        run.common,
        _PLANS if isinstance(run, PlanRun) else _RUNS,
        run.id + ".json",
        data,
        max_bytes=len(data),
    ):
        raise DeliveryError(
            "Cannot save delivery progress. Check the Git directory and disk space."
        )


def alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def own(record: Run | PlanRun) -> None:
    """Make this process the only one that advances the work. Save it afterwards."""
    record.controller = os.getpid()
    record.job = jobs.attach(record)


def controller_alive(record: Run | PlanRun) -> bool:
    """A browser job also holds a lock, which a reused PID after a restart cannot."""
    return alive(record.controller) and (record.job is None or jobs.held(record.common, record.job))


def busy(run: Run) -> bool:
    return controller_alive(run) or alive(run.writer)


def _same_pr(left: Run, right: Run) -> bool:
    if left.pr is None or left.pr != right.pr:
        return False
    # A number is still reserved until the initial publication is confirmed.
    a, b = left.publication.confirmed, right.publication.confirmed
    return a is None or b is None or a.node_id == b.node_id


def conflict(proposal: Run) -> Run | None:
    scaffold = proposal.preview.scaffold
    selected = proposal.pr or (scaffold.pr if scaffold else None)
    confirmed = proposal.publication.confirmed
    node = confirmed.node_id if confirmed else scaffold.node_id if scaffold else None
    for other in history(proposal.common):
        if other.phase == "published" and not busy(other):
            continue
        if (
            other.branch == proposal.branch
            or other.destination_branch == proposal.destination_branch
            or other.checkout == proposal.checkout
            or other.preview.key == proposal.preview.key
            or _same_pr(proposal, other)
        ):
            if proposal.adoption and selected and other.pr:
                actual = other.publication.confirmed
                if selected != other.pr or (node and actual and node != actual.node_id):
                    raise DeliveryError("This checkout already has a delivery for a different PR.")
            return other
    return None


def active_task_elsewhere(
    common: Path, task: TaskKey, *, adopting: PullRequestKey | None = None
) -> bool:
    """A saved live controller also owns the task when it came from a terminal."""
    for repository in personal.registry().projects:
        if repository.common_dir == common:
            continue
        for run in history(repository.common_dir):
            if run.preview.key != task or not busy(run):
                continue
            if adopting and run.adoption and run.pr and run.pr != adopting:
                continue
            return True
    return False


def claim_lock(common: Path) -> AbstractContextManager[None]:
    return safe_state.hold_state_file(common, ("delivery",), "claim.lock")


def claim(run: Run, *, resume: bool = False) -> Run:
    """Serialize just the claim. Independent branches can use the same base."""
    before = personal.registration(run.common)
    if before is None:
        # Standalone delivery needs no home job state. Registration cannot overtake its save.
        with personal.legacy_registry_lock(), claim_lock(run.common):
            if (before := personal.registration(run.common)) is None:
                return _claim_here(run, resume=resume)
    with jobs.launching(Path.home()), personal.registry_lock(), claim_lock(run.common):
        if personal.registration(run.common) != before:
            raise DeliveryError("Registration changed. Start again from this checkout.")
        adopting = run.pr if run.adoption else None
        if adopting and run.publication.confirmed:
            require_registered_pr_available(run.common, run.publication.confirmed)
        jobs.require_task_available(run.common, run.preview.key, adopting=adopting)
        return _claim_here(run, resume=resume)


def _claim_here(run: Run, *, resume: bool) -> Run:
    with file_lock(run.common / ".wade/delivery", create_parent=False):
        other = conflict(run)
        if other and not (resume and other.id == run.id and not busy(other)):
            return other
        if resume:
            if other is None:
                raise DeliveryError("The saved delivery is missing. Check its history.")
            if other.updated != run.updated:
                # Reload the unowned snapshot in the claim lock. Never overwrite newer work.
                if other.phase == "published" or other.writer:
                    return other
                for name in Run.model_fields:
                    setattr(run, name, getattr(other, name))
            run.writer = None
        own(run)
        save(run)
        return run


def _read_budget(home: Path, key: str) -> PublishedReview | None:
    try:
        raw = safe_state.read_state_file_strict(home, _REVIEWS, key, max_bytes=sys.maxsize)
        return PublishedReview.model_validate_json(raw)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
        raise DeliveryError("Cannot verify the PR's existing review allowance.") from exc
    except ValidationError:
        raise DeliveryError("Cannot verify the PR's existing review allowance.") from None


def saved_budget(run: Run) -> PublishedReview | None:
    """Offline views need the same PR identity as a live review."""
    pull = run.publication.confirmed
    return pr_budget(pull, None) if pull and pull.key == run.pr else None


def _release(budget: PublishedReview, attempt: Attempt) -> PublishedReview:
    # Only Magoo reserves a head per invocation. Never remove a GitHub request.
    if budget.heads and budget.heads[-1] == attempt.head and len(budget.heads) == attempt.round:
        return budget.model_copy(
            update={"heads": budget.heads[:-1], "limit": budget.limit - int(attempt.extra_round)}
        )
    return budget


def pr_budget(
    pr: PullRequestKey | Pull,
    choice: ReviewChoice | None,
    *,
    spend_on: str | None = None,
    report: ReviewReport | None = None,
    request: ReviewRequest | None = None,
    attempt: Attempt | None = None,
    extend: bool = False,
) -> PublishedReview:
    """Remember the first PR limit and recipients, even across separate clones."""
    node_id = None
    if isinstance(pr, Pull):
        node_id, pr = pr.node_id, pr.key
    reading = choice is None and spend_on is None and not report and not request and not attempt
    home = Path.home()
    key = hashlib.sha256(pr.model_dump_json().encode()).hexdigest() + ".json"
    with file_lock(home / ".wade" / Path(*_REVIEWS) / key, create_parent=False):
        budget = _read_budget(home, key)
        if budget and budget.pr == pr and node_id and budget.node_id != node_id:
            # A reused address or an old record without an ID cannot identify this PR.
            # Preserve that record and serialize both files under the address lock.
            key = hashlib.sha256(f"{key}:{node_id}".encode()).hexdigest() + ".json"
            budget = _read_budget(home, key)
        if budget is None:
            budget = PublishedReview(
                pr=pr,
                node_id=node_id,
                limit=choice.max_rounds if choice else 0,
                reviewers=choice.reviewers if choice else (),
                bots=choice.bots if choice else (),
                automatic=choice.automatic if choice else (),
                magoo_profile=choice.profile if choice and choice.runner == "magoo" else None,
                magoo_expected=bool(choice and choice.runner == "magoo" and not choice.optional),
            )
        if budget.pr != pr or (node_id and budget.node_id != node_id):
            raise DeliveryError("The review record belongs to another PR.")
        previous = budget.attempts[-1] if budget.attempts else None
        if (
            previous
            and previous.outcome == "running"
            and previous.magoo
            and not alive(previous.magoo.owner)
        ):
            previous.outcome = "failed"
            previous.finished = datetime.now(UTC)
            budget = _release(budget, previous)
        if reading:
            return budget  # A lookup cannot establish the initial allowance.
        if (spend_on is not None or request or attempt) and (
            not choice
            or choice.reviewers != budget.reviewers
            or choice.bots != budget.bots
            or choice.automatic != budget.automatic
            or choice.profile != budget.magoo_profile
        ):
            raise DeliveryError("Review recipients changed. Confirm the new request first.")
        if request:
            # Reserve each external operation before sending. Multiple people and
            # bot requests for this head together spend just one round.
            allowed = (
                set(budget.bots) - set(budget.automatic) if request.bot else set(budget.reviewers)
            )
            if not request.recipients or not allowed.issuperset(request.recipients):
                raise DeliveryError("Unexpected recipient for this review.")
            same = [r for r in budget.requests if r.head == request.head]
            if any(
                r.bot == request.bot and set(r.recipients).intersection(request.recipients)
                for r in same
            ):
                raise DeliveryError("Already requested. Refresh the PR to see the result.")
            if not same:
                spend_on = request.head
            budget = budget.model_copy(update={"requests": (*budget.requests, request)})
        if attempt:
            if not attempt.magoo or not budget.magoo_profile or attempt.stage != "pr_review":
                raise DeliveryError("Cannot verify the Magoo PR attempt.")
            prior = budget.attempts[-1] if budget.attempts else None
            if attempt.outcome == "running":
                if attempt.round != len(budget.heads) + 1 or (
                    prior
                    and prior.outcome == "running"
                    and prior.magoo
                    and alive(prior.magoo.owner)
                ):
                    raise DeliveryError("Another review started. Refresh the PR.")
                attempt.link_retry(budget.attempts)
                attempt.extra_round = extend and len(budget.heads) == budget.limit
                spend_on = attempt.head
                budget = budget.model_copy(update={"attempts": (*budget.attempts, attempt)})
            else:
                if not prior or prior.id != attempt.id or prior.outcome != "running":
                    raise DeliveryError("This PR review is no longer pending.")
                budget = budget.model_copy(update={"attempts": (*budget.attempts[:-1], attempt)})
                if not attempt.spends_round:
                    budget = _release(budget, prior)
        if spend_on is not None:
            if not attempt and spend_on in budget.heads:
                raise DeliveryError("A review is already recorded for this head.")
            if extend and len(budget.heads) == budget.limit:
                budget = budget.model_copy(update={"limit": budget.limit + 1})
            if len(budget.heads) >= budget.limit:
                raise DeliveryError(
                    "No PR review rounds remain. Review the limit before extending it."
                )
            budget = budget.model_copy(update={"heads": (*budget.heads, spend_on)})
        if report:
            partial = (
                attempt
                and attempt.incomplete
                and attempt.magoo
                and report.incomplete
                and report.id == attempt.id
                and report.head == attempt.magoo.plan.target.checkout_revision
                and report.base == attempt.magoo.plan.target.base_revision
            )
            if report.head not in budget.heads and not partial:
                raise DeliveryError("No PR review was recorded for that commit.")
            existing = next((r for r in budget.reports if r.id == report.id), None)
            if existing and existing != report:
                raise DeliveryError("A PR review report changed after it was recorded.")
            if not existing:
                budget = budget.model_copy(update={"reports": (*budget.reports, report)})
        data = budget.model_dump_json().encode()
        if not safe_state.atomic_write_state_file(home, _REVIEWS, key, data, max_bytes=len(data)):
            raise DeliveryError("Could not record the PR review allowance.")
        return budget
