"""Capacity evidence and approval identity for a standalone headless review."""

from __future__ import annotations

import hashlib
import json

from crossby import api


def eligible(preview: api.CapacityPreview) -> bool:
    """Require fresh bound headroom and reject known overruns."""
    return bool(preview.status == "available" and preview.windows) and all(
        window.fit != "exceeds"
        and (
            window.reading.unlimited
            or (window.remaining_percent or 0) > 0
            or (window.remaining_requests or 0) > 0
        )
        for window in preview.windows
    )


def rank(preview: api.CapacityPreview) -> tuple[bool, float]:
    limit = preview.limiting_window
    remaining = limit.remaining_percent if limit else None
    return all(window.fit == "fits" for window in preview.windows), (
        remaining if remaining is not None else -1
    )


def summarize(preview: api.CapacityPreview) -> str:
    limit = preview.limiting_window
    if limit is None:
        return preview.reason or "No bound quota window reported."
    if limit.remaining_percent is not None:
        capacity = f"{limit.remaining_percent:.1f}% remaining"
    elif limit.remaining_requests is not None:
        capacity = f"{limit.remaining_requests} requests remaining"
    else:
        capacity = "remaining capacity unknown"
    estimate = limit.estimate
    cost = (
        f"estimated {estimate.quantity:g} {estimate.unit.replace('_', ' ')} "
        f"({estimate.confidence} confidence, {estimate.sample_count} samples)"
        if estimate
        else "run consumption unknown"
    )
    observed = (
        preview.observed_at.isoformat(timespec="seconds") if preview.observed_at else "unknown"
    )
    return (
        f"{limit.reading.name} ({limit.reading.period or 'period unknown'}), {capacity}, "
        f"{cost}, {preview.source or 'provider'} at {observed}"
    )


def approval_id(
    target: api.CapacityTarget,
    *,
    head: str,
    content: str,
    staged: bool,
    sandbox: bool,
    method_digest: str,
    timeout: int | None,
) -> str:
    """Bind approval to the launch binding and reviewed input, excluding telemetry."""
    binding = {
        "target": target.model_dump(mode="json"),
        "head": head,
        "content_sha256": hashlib.sha256(content.encode()).hexdigest(),
        "staged": staged,
        "sandbox": sandbox,
        "method_digest": method_digest,
        "timeout": timeout,
    }
    return hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()[:24]
