"""Compare two proposals on the same input. Only the controller can move the delivery branch."""

from __future__ import annotations

import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Literal
from uuid import uuid4

from crossby import api

from wade.git import candidate, delivery_work, specialist_edits
from wade.models.run import (
    Alternative,
    Attempt,
    Authorization,
    Comparison,
    Proposal,
    Reply,
    Run,
    Submission,
)
from wade.services import approval, requirements
from wade.services.delivery import (
    handoff,
    preparation,
    records,
    runtime,
    specialists,
    verification,
)
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS
from wade.ui import prompts
from wade.utils.templates import load_prompt_template


def _option(run: Run, label: Literal["A", "B"]) -> Alternative:
    tag = f"{run.id[:12]}-{label.lower()}"
    return Alternative(
        label=label,
        branch=f"wade-alt/{tag}",
        checkout=run.checkout.with_name(f"{run.checkout.name}-{tag}"),
    )


def _local(run: Run, choice: Alternative, start: str) -> Run:
    """An unsaved view for Git operations. No PR and no separate delivery."""
    return run.model_copy(
        update={
            "checkout": choice.checkout,
            "branch": choice.branch,
            "head": start,
            "start": start,
            "pr": None,
            "pr_branch": None,
        }
    )


def _start(run: Run) -> Comparison:
    if run.fingerprint is not None and candidate.fingerprint(run) != run.fingerprint:
        raise DeliveryError("Inspect the changes to the delivery checkout before comparing.")
    start = specialist_edits.comparison_start(run)
    run.fingerprint = candidate.fingerprint(run)
    result = Comparison(
        start=start,
        fingerprint=run.fingerprint,
        scope=requirements.agreement(run.preview),
        options=(_option(run, "A"), _option(run, "B")),
    )
    run.comparison = result
    run.phase = "preparing"
    run.next_action = "Preparing two alternatives."
    records.save(run)
    return result


def _materialize(local: Run, choice: Alternative, proposal: Proposal) -> None:
    paths = specialists.proposed_paths(local, proposal)
    tree = specialist_edits.apply(
        local,
        proposal.edits,
        lambda tree: verification.protect_checks(local, local.start, tree, paths),
    )
    choice.head = specialist_edits.save_alternative(local, tree)
    choice.summary = proposal.summary


def _generate(run: Run, comparison: Comparison) -> None:
    pair = run.preview.recipe.alternatives
    assert pair
    inputs = []
    for option, person in zip(comparison.options, pair, strict=True):
        local = _local(run, option, comparison.start)
        if not option.prepared:
            candidate.prepare(local)
            option.prepared = True
            records.save(run)
        elif delivery_work.clean(local) != comparison.start:
            raise DeliveryError(f"Inspect the changed comparison checkout at {local.checkout}.")
        local.fingerprint = candidate.fingerprint(local)
        prompt = load_prompt_template("alternative.md").format(
            task=specialists.task_material(run),
            method=run.methods["writer"],
            cleanup=runtime.cleanup_note(run.methods, "implementation_cleanup"),
            tests=run.test_first.expected_failure if run.test_first else "Use the existing suite.",
            approach=load_prompt_template(f"approach-{option.label.lower()}.md").strip(),
        )
        req = runtime.request(
            person,
            local.checkout,
            prompt,
            schema=Proposal,
            timeout_seconds=run.preview.recipe.helper_timeout_seconds,
        )
        runtime.check_review(req)
        attempt = Attempt(
            stage="alternative",
            participant=person,
            material=hashlib.sha256(prompt.encode()).hexdigest(),
            base=(run.trusted or run.preview.target).revision,
            head=comparison.start,
            scope=comparison.scope,
        )
        inputs.append((req, local, attempt, option))
    # The pair is one launch. A failed checkout or preflight spends neither call.
    for _, _, attempt, option in inputs:
        option.attempt_id = attempt.id
        run.attempts.append(attempt)
    run.next_action = "Comparing two approaches."
    records.save(run)

    # Crossby runs two independent CLI processes. The controller alone updates
    # attempts, applies proposals and writes the shared run record.
    cancel = threading.Event()
    with ThreadPoolExecutor(max_workers=2) as workers:
        try:
            pending = {
                workers.submit(api.ask, req, cancel=cancel): (local, attempt, option)
                for req, local, attempt, option in inputs
            }
            for call in as_completed(pending):
                local, attempt, option = pending[call]
                try:
                    proposal = runtime.collect(attempt, Proposal, call.result)
                    _materialize(local, option, proposal)
                except SETUP_ERRORS as exc:
                    option.problem = str(exc)
                finally:
                    runtime.finish(run, attempt, checkout=local.checkout)
        finally:
            cancel.set()


def _show(run: Run, comparison: Comparison) -> list[Alternative]:
    pair = run.preview.recipe.alternatives
    assert pair
    choices = []
    for choice, person in zip(comparison.options, pair, strict=True):
        attempt = next((a for a in run.attempts if a.id == choice.attempt_id), None)
        cost = attempt.usage.reported_cost_usd if attempt and attempt.usage else None
        price = f"${cost:.4f}" if cost is not None else "cost unknown"
        prompts.note(f"{choice.label} · {person.tool} · {price} · {choice.checkout}")
        if not choice.head:
            prompts.note(choice.problem or "No completed proposal. Inspect the saved branch.")
            continue
        prompts.note(choice.summary)
        changes = delivery_work.paths(run.checkout, comparison.start, choice.head)
        prompts.note("Changed " + ", ".join(changes))
        prompts.note(f"git diff {comparison.start} {choice.head}")
        choices.append(choice)
    if len(choices) == 2:
        a, b = choices
        assert a.head and b.head
        patch = delivery_work.patch(run.checkout, a.head, b.head)
        prompts.note("Difference from A to B" if patch else "Both versions produce the same files.")
        lines = patch.decode(errors="replace").splitlines()
        for line in lines[:40]:
            prompts.note(line[:250])
        if len(lines) > 40 or any(len(line) > 250 for line in lines):
            prompts.note(f"Full comparison · git diff {a.head} {b.head}")
    return choices


def _choose(run: Run, comparison: Comparison) -> None:
    current = comparison.scope == requirements.agreement(
        run.preview
    ) and comparison.fingerprint == candidate.fingerprint(run)
    if current and not any(option.attempt_id for option in comparison.options):
        _generate(run, comparison)
    choices = _show(run, comparison)
    if not current:
        prompts.note(
            "The task or working files changed. Continue with the writer on the current work."
        )
        choices.clear()
    names = [f"Use {c.label} · {c.branch}" for c in choices]
    selected = approval.choose(
        "Which approach should WADE check and review?",
        [
            "Keep the work and decide later",
            *names,
            f"Continue with {run.preview.recipe.writer.tool} on {run.branch}",
        ],
        preparation.resume_command(run),
    )
    if selected == 0:
        raise DeliveryError("Alternatives saved. Resume to choose without new calls.")
    if selected > len(choices):
        comparison.selected = "writer"
        run.next_action = None
        records.save(run)
        return

    chosen = choices[selected - 1]
    assert chosen.head
    local = _local(run, chosen, comparison.start)
    if (
        delivery_work.clean(local) != chosen.head
        or candidate.fingerprint(run) != comparison.fingerprint
    ):
        raise DeliveryError("Work changed during comparison. Review the edits before continuing.")
    specialist_edits.stage_alternative(run, comparison.start, chosen.head)
    comparison.selected = chosen.label
    run.approvals.append(
        Authorization(
            action="alternative",
            evidence=chosen.head,
            description=f"Use {chosen.label} on {run.branch}.",
        )
    )
    run.fingerprint = candidate.fingerprint(run)
    run.submission = Submission(ticket=run.ticket, fingerprint=run.fingerprint)
    run.ticket = uuid4().hex
    run.phase = "closing"
    run.next_action = None
    run.reply = None
    records.save(run)


def compare(run: Run) -> Reply | None:
    """Resume at selection. Never spend another pair of calls for a parked run."""
    if not run.preview.recipe.alternatives or (run.comparison and run.comparison.selected):
        return None
    try:
        _choose(run, run.comparison or _start(run))
    except SETUP_ERRORS as exc:
        run.phase = "parked"
        run.next_action = str(exc)
        records.save(run)
        return handoff.progress(run)
    return None


def retained(run: Run, history: list[Run] | None = None) -> list[Run]:
    """Collect only the option checkouts created for this PR, including earlier deliveries.

    Pass the repository's `history` when it was just read for several deliveries.
    """
    pr = run.publication.confirmed
    if not pr or pr.key != run.pr:
        return []
    result = []
    for saved in records.pr_runs(run.common, pr, history):
        if saved.phase != "published" or not saved.comparison:
            continue
        for choice in saved.comparison.options:
            if not choice.prepared or not choice.checkout.exists():
                continue
            expected = _option(saved, choice.label)
            if (expected.branch, expected.checkout) != (choice.branch, choice.checkout):
                raise DeliveryError("The saved alternative location changed. Inspect it first.")
            local = _local(saved, choice, saved.comparison.start)
            local.head = choice.head or saved.comparison.start
            result.append(local)
    return result
