"""Reported delegation accounting, kept outside disposable worktrees."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import structlog
from crossby.models.ai import TokenUsage

from wade.git.repo import GitError, get_git_common_dir
from wade.models.delegation import DelegationRequest, DelegationResult, DelegationUsageAttempt
from wade.utils.safe_state import atomic_write_state_file

logger = structlog.get_logger()
_METRICS = (
    "total_tokens",
    "input_tokens",
    "output_tokens",
    "cached_tokens",
    "premium_requests",
    "reported_cost_usd",
    "tool_steps",
)


def combine_attempt_usage(attempts: tuple[DelegationUsageAttempt, ...]) -> TokenUsage | None:
    """Each attempt starts a fresh session; sum reported fields, never infer missing ones."""
    usages = [attempt.usage for attempt in attempts if attempt.usage is not None]
    if not usages:
        return None
    if len(attempts) == 1:
        return usages[0].model_copy(deep=True)
    values: dict[str, Any] = {}
    for metric in _METRICS:
        reported = [
            getattr(usage, metric) for usage in usages if getattr(usage, metric) is not None
        ]
        values[metric] = sum(reported) if reported else None
    return TokenUsage(
        **values, model_breakdown=[row for usage in usages for row in usage.model_breakdown]
    )


def save_usage_receipt(request: DelegationRequest, result: DelegationResult) -> Path | None:
    """Replace the same operation's snapshot atomically; never store prompts or feedback."""
    if request.cwd is None or request.invocation_id is None or not result.usage_attempts:
        return None
    try:
        raw = get_git_common_dir(request.cwd)
        if raw is None:
            return None
        common = (
            (request.cwd / raw).resolve() if not Path(raw).is_absolute() else Path(raw).resolve()
        )
        filename = hashlib.sha256(request.invocation_id.encode()).hexdigest() + ".json"
        content = json.dumps(
            {
                "schema_version": 1,
                "scope": "reported_usage_across_launched_attempts",
                "operation_id": request.invocation_id,
                "operation": request.operation,
                "tool": request.ai_tool,
                "model": request.model,
                "success": result.success,
                "timed_out": result.timed_out,
                "usage": result.usage.model_dump(mode="json") if result.usage else None,
                "attempts": [attempt.model_dump(mode="json") for attempt in result.usage_attempts],
            }
        ).encode()
        if atomic_write_state_file(common, ("usage", "delegations"), filename, content):
            return common / ".wade" / "usage" / "delegations" / filename
    except (OSError, GitError, ValueError) as exc:
        logger.warning("delegation.usage_receipt_unavailable", reason=type(exc).__name__)
        return None
    logger.warning("delegation.usage_receipt_unavailable", reason="unsafe_or_unwritable")
    return None


def usage_summary(result: DelegationResult) -> str | None:
    if result.usage is None:
        return None
    metrics = [
        f"{name}={getattr(result.usage, name)}"
        for name in _METRICS
        if getattr(result.usage, name) is not None
    ]
    if not metrics:
        return None
    reported = sum(attempt.usage is not None for attempt in result.usage_attempts)
    return f"Reported usage ({reported}/{len(result.usage_attempts)} attempts): " + ", ".join(
        metrics
    )
