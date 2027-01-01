"""Read the same local setup report in Settings and the terminal."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Any

from crossby.models.ai import AIToolID


def inspect(
    path: Path, *, ai: AIToolID | None = None, accounts: bool = False, versions: bool = True
) -> tuple[dict[str, Any] | None, str]:
    # Earlier 0.97 installations can still register a repository or prepare a draft.
    try:
        checks = import_module("crossby.prerequisites")
    except ModuleNotFoundError as exc:
        if exc.name != "crossby.prerequisites":
            raise
        return None, (
            "Prerequisite checks unavailable. Update the Crossby library in the WADE "
            "environment (uv tool upgrade wade-cli) or install both from matching sources."
        )
    try:
        report = checks.inspect_setup(
            path.resolve(),
            product="wade",
            accounts=accounts,
            versions=versions,
            tools=[ai.value] if ai else None,
        )
        return report, checks.format_setup(report)
    except (OSError, RuntimeError, ValueError):
        return (
            None,
            "Could not inspect prerequisites. Check your PATH and rerun wade init --check-only.",
        )
