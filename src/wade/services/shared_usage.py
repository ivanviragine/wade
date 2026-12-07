"""Publish provider attempt metadata to Crossby's local usage history."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import structlog
from crossby import api
from crossby.models.ai import AIToolID, EffortLevel, TokenUsage

logger = structlog.get_logger()


def has_provider_evidence(usage: TokenUsage | None) -> bool:
    """Recognize native session identity or any reported metric, including zero."""
    return usage is not None and bool(
        usage.session_id
        or usage.model_breakdown
        or any(
            value is not None
            for value in usage.model_dump(include=set(api.RunUsage.model_fields)).values()
        )
    )


def record_provider_usage(
    *,
    attempt_id: str,
    workflow: str,
    project: Path,
    working_dir: Path,
    tool: AIToolID | str,
    model: str | None,
    effort: EffortLevel | None,
    started_at: datetime,
    outcome: str,
    usage: TokenUsage | None,
    source: str,
    scope: Literal["invocation", "session"] = "invocation",
    diff_lines: int | None = None,
    before: api.CapacityPreview | None = None,
) -> None:
    """Keep provider usage independent of receipts and optional quota sampling."""
    finished_at = datetime.now(UTC)
    try:
        metrics = (
            api.RunUsage.model_validate(
                {
                    **usage.model_dump(include=set(api.RunUsage.model_fields)),
                    "scope": scope,
                    "source": source,
                }
            )
            if usage is not None
            else None
        )
        observed = {item.model for item in usage.model_breakdown if item.model} if usage else set()
        effective_model = (
            model if not observed else next(iter(observed)) if len(observed) == 1 else None
        )
        attempt = api.UsageAttempt.model_validate(
            {
                "attempt_id": f"wade:{attempt_id}",
                "app": "wade",
                "workflow": workflow,
                "project": project.resolve(),
                "working_dir": working_dir.resolve(),
                "tool": tool,
                "model": effective_model,
                "effort": effort,
                "started_at": started_at,
                "finished_at": finished_at,
                "outcome": outcome,
                "usage": metrics,
                "diff_lines": diff_lines,
            }
        )
        if before is not None and outcome != "cancelled":
            try:
                (after,) = api.preview_capacity((before.target,), estimate_runs=False)
                charges = api.measure_capacity_charges(attempt, before, after)
                attempt = attempt.model_copy(update={"quota_charges": charges})
            except (api.UsageHistoryError, OSError, ValueError) as exc:
                logger.warning("usage.quota_measurement_unavailable", reason=type(exc).__name__)
        api.record_usage_attempt(attempt)
    except (api.UsageHistoryError, OSError, ValueError) as exc:
        logger.warning("usage.shared_history_unavailable", reason=type(exc).__name__)
