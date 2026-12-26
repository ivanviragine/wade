"""Optional installed CLI readback against GitHub. Never create or edit live tasks."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPOSITORY = os.environ.get("WADE_LIVE_REPO") or os.environ.get("E2E_REPO")

pytestmark = [
    pytest.mark.live_gh,
    pytest.mark.skipif(
        os.environ.get("RUN_LIVE_GH_TESTS") != "1" or not REPOSITORY,
        reason="Set RUN_LIVE_GH_TESTS=1 and WADE_LIVE_REPO to a configured checkout.",
    ),
]


def test_list_and_read_same_issue() -> None:
    assert REPOSITORY
    cwd = Path(REPOSITORY)
    from wade.models.config import ProviderID
    from wade.services.project_tasks import settings

    assert settings(cwd).provider.name == ProviderID.GITHUB
    command = [sys.executable, "-I", "-m", "wade", "task"]
    issues = json.loads(
        subprocess.check_output(
            [*command, "list", "--state", "all", "--json"],
            cwd=cwd,
            timeout=90,
        )
    )
    assert isinstance(issues, list)
    if not issues:
        pytest.skip("Supply a project with at least one visible issue for readback")
    number = issues[0]["number"]
    detail = json.loads(
        subprocess.check_output(
            [*command, "read", number, "--json"],
            cwd=cwd,
            timeout=90,
        )
    )
    assert detail["number"] == number and detail["url"] == issues[0]["url"]
