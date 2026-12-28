"""Optional Claude Code test of WADE's read-only structured assessment contract."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from crossby import api
from crossby.models.ai import AIToolID

from wade.models.recipe import Participant
from wade.models.run import Assessment
from wade.services.delivery import runtime
from wade.utils.templates import load_prompt_template

AI_TOOL = os.environ.get("WADE_LIVE_AI_TOOL", "claude")
AI_MODEL = os.environ.get("WADE_LIVE_AI_MODEL", "claude-haiku-4.5")


def _parse_live_timeout(raw: str | None) -> int:
    """Parse timeout env safely and fall back to a sane default."""
    if raw is None:
        return 45
    try:
        parsed = int(raw)
    except ValueError:
        return 45
    return parsed if parsed > 0 else 45


AI_TIMEOUT = _parse_live_timeout(os.environ.get("WADE_LIVE_AI_TIMEOUT"))

pytestmark = [
    pytest.mark.live_ai,
    pytest.mark.skipif(
        os.environ.get("RUN_LIVE_AI_TESTS") != "1",
        reason="Live AI tests disabled (set RUN_LIVE_AI_TESTS=1)",
    ),
]


@pytest.fixture(autouse=True)
def require_live_ai_prereqs() -> None:
    if AI_TOOL != "claude":
        pytest.skip(f"This smoke test supports claude live AI smoke (got {AI_TOOL!r})")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        pytest.skip("ANTHROPIC_API_KEY is required for live AI smoke tests")
    if not shutil.which("claude"):
        pytest.skip("claude CLI binary not found in PATH")


def test_claude_structured_assessment(tmp_path: Path) -> None:
    person = Participant(tool=AIToolID.CLAUDE, model=AI_MODEL)
    prompt = load_prompt_template("delivery-review.md") + (
        "\n\nTask: Fix the spelling of 'preview' in the README."
        "\n\nDiff:\n--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-Preveiw\n+Preview\n"
    )
    request = runtime.request(person, tmp_path, prompt).model_copy(
        update={"timeout_seconds": AI_TIMEOUT}
    )
    runtime.check_review(request)
    result = runtime.structured(api.ask(request), person, Assessment)
    assert result.summary.strip() and result.covers_task
    assert result.docs == "updated" and "README.md" in result.docs_paths
