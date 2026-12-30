"""Content-bound choices and the shared implementation repair allowance."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable

from wade.models.run import Authorization, Reply, Run
from wade.services import approval
from wade.services.delivery.preparation import resume_command


def digest(*items: object) -> str:
    return hashlib.sha256(json.dumps(items, sort_keys=True, default=str).encode()).hexdigest()


def decide(run: Run, action: str, evidence: str, description: str) -> Reply | None:
    if any(item.action == action and item.evidence == evidence for item in run.approvals):
        return None
    return decision(run, Authorization(action=action, evidence=evidence, description=description))


def decision(run: Run, question: Authorization) -> Reply:
    """Keep the original decision and render its command for the current terminal."""
    return Reply(
        kind="decision",
        message=(
            f"{question.description} Decide with {resume_command(run)}."
            if approval.can_confirm()
            else approval.pending(question.description, resume_command(run))
        ),
        question=question,
    )


def extension(run: Run, stage: str, limit: int, spent: int) -> Reply | None:
    action = f"extend:{stage}"
    allowed = limit + sum(item.action == action for item in run.approvals)
    if spent < allowed:
        return None
    return decide(
        run,
        action,
        digest(run.id, stage, spent),
        f"Used {spent} of {allowed} {stage.replace('_', ' ')} rounds. Allow one more?",
    )


def repair(run: Run, problems: Iterable[str]) -> Reply:
    detail = "\n".join(f"- {item}" for item in problems)
    failure = digest(run.head, run.preview.scope_digest, detail)
    if run.last_failure == failure:
        return Reply(
            kind="parked", message=f"Same failure on unchanged work. Inspect it first.\n{detail}"
        )
    extra = extension(run, "repair", run.preview.recipe.max_repairs, run.repairs)
    if extra:
        return extra
    run.last_failure = failure
    run.repairs += 1
    return Reply(
        kind="repair",
        message="Check these findings, correct or explain, and submit again.\n" + detail,
    )
