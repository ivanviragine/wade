"""Read local review metadata or preview one request already visible in Today."""

from __future__ import annotations

import shlex
import shutil
import subprocess
from pathlib import Path

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.git.checkout import origin_repository
from wade.models.activity import Exclusions, Registration
from wade.models.cockpit import Overview
from wade.models.daily import PullFact
from wade.models.reading import (
    REVIEW,
    LocalReviews,
    RequestedReview,
    ReviewHint,
    ReviewHistory,
)
from wade.models.repo_groups import Scope
from wade.services import cockpit_targets, daily_sources, personal, repo_groups
from wade.services.delivery import magoo
from wade.services.delivery.records import DeliveryError
from wade.utils import process

_CHANGED = "Review or repository changed. Refresh Today and try again."


def offers(view: Overview) -> dict[str, tuple[str, ...]]:
    """Hide unavailable actions without exposing private exclusion patterns."""
    return {
        "local_reviews": tuple(k for k, rules in view.rules.items() if rules == Exclusions()),
        "review_previews": tuple(
            k for k, rules in view.rules.items() if not rules.paths and not rules.lists
        ),
    }


def _place(repo: str | None, view: Overview, request: LocalReviews) -> Registration:
    if request.mark != view.marks.get(request.project):
        raise ConfigError(_CHANGED)
    project = cockpit_targets.place(repo, request.project, mark=request.mark)
    if request.group and project not in repo_groups.covered(Scope(project=request.group)):
        raise ConfigError(_CHANGED)
    if personal.exclusions(project) != view.rules.get(project.alias):
        raise ConfigError(_CHANGED)
    return project


def _pending(root: Path, name: str, status: str, label: str) -> str:
    binary = shutil.which(name)
    if not binary:
        return f"{name} is not installed."
    try:
        result = process.run_project_command(
            [str(Path(binary).absolute()), "runs", "--worktrees", "--json"], cwd=root, timeout=5
        )
        if result.returncode or len(result.stdout) > 2_000_000:
            raise ValueError
        history = ReviewHistory.model_validate_json(result.stdout, strict=True)
    except (ValueError, process.CommandError, subprocess.TimeoutExpired):
        return f"Cannot read {name} history. Check {name} runs --worktrees."
    matches = [f"#{row.run} ({row.store})" for row in history.runs if row.status == status]
    return f"{label} · " + (", ".join(matches) or "none")


def _selected(view: Overview, request: RequestedReview, origin: str) -> PullFact:
    for card in view.cards:
        if card.key != request.card:
            continue
        for pull in card.work.pulls:
            if request.project not in card.work.seen_by(pull):
                continue
            part = card.work.parts.get(request.project)
            observed = part.observations.get(pull.url, pull) if part else pull
            if (
                observed.requested
                and observed.state == "ready"
                and observed.key.number == request.number
                and observed.key.repository.casefold() == origin.casefold()
                and observed.head == request.head
            ):
                return observed
    raise ConfigError(_CHANGED)


def _preview(root: Path, view: Overview, request: RequestedReview) -> ReviewHint:
    origin = origin_repository(root)
    if not origin:
        raise ConfigError(_CHANGED)
    pull = _selected(view, request, origin)
    pr = daily_sources.requested_review(pull, view.rules[request.project])
    if not pr:
        raise ConfigError(_CHANGED)
    try:
        message = magoo.preview_request(root, pr)
    except (DeliveryError, OSError):
        raise ConfigError(
            "Cannot verify the Magoo preview. Check the installation, profile and PR access."
        ) from None
    if origin_repository(root) != origin:
        raise ConfigError(_CHANGED)
    url = f"https://{origin}/pull/{pr.key.number}"
    return ReviewHint(message=message, command=shlex.join(["magoo", "ui", "--pr", url]))


def respond(repo: str | None, view: Overview | None, body: bytes, *, offline: bool) -> ReviewHint:
    try:
        request = REVIEW.validate_json(body)
    except ValidationError:
        raise ConfigError(_CHANGED) from None
    if view is None:
        raise ConfigError(_CHANGED)
    project = _place(repo, view, request)
    rules = view.rules[project.alias]
    if isinstance(request, RequestedReview):
        if offline or view.offline or view.saved or rules.paths or rules.lists:
            raise ConfigError("Use a fresh online view without path or list exclusions.")
        hint = _preview(project.root, view, request)
    elif rules != Exclusions():
        return ReviewHint(
            message="Local review history is hidden for repositories with exclusions."
        )
    else:
        hint = ReviewHint(
            message=" · ".join(
                (
                    _pending(project.root, "magoo", "draft", "Magoo drafts"),
                    _pending(project.root, "comitia", "waiting", "Comitia waiting for you"),
                )
            )
        )
    if project != _place(repo, view, request):
        raise ConfigError(_CHANGED)
    return hint
