"""Exercise standalone approval while keeping preview and frozen sessions isolated."""

from __future__ import annotations

import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.ai_tools import AbstractAITool
from typer.testing import CliRunner

from wade.cli.main import app
from wade.models.delegation import DelegationMode, DelegationResult
from wade.services import review_delegation_service

_CANDIDATES = [
    "--capacity-candidate",
    "grok:composer-2.5:none",
    "--capacity-candidate",
    "grok:composer-2.5-fast:none",
]


def _reading(target: api.CapacityTarget, remaining: int) -> api.CapacityPreview:
    window = api.CapacityWindow(
        reading=api.QuotaWindow(name="Included", period="weekly", used_percent=100 - remaining),
        pool_key="fixture-pool",
        window_id="fixture-window",
        account_verified=True,
        stable_pool=True,
        can_measure_account_delta=True,
        remaining_percent=remaining,
    )
    return api.CapacityPreview(
        target=target,
        status="available",
        source="fixture",
        observed_at=datetime.now(UTC),
        windows=(window,),
        limiting_window=window,
    )


@pytest.fixture
def capacity_repo(tmp_wade_project: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    subprocess.run(["git", "branch", "-M", "main"], cwd=tmp_wade_project, check=True)
    monkeypatch.chdir(tmp_wade_project)
    (tmp_wade_project / "README.md").write_text("# Changed\n")
    monkeypatch.setattr(AbstractAITool, "preflight_headless_session", Mock())
    return tmp_wade_project


def test_preview_approval_pins_binding_and_does_not_write_review_state(
    capacity_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read(targets: tuple[api.CapacityTarget, ...]) -> tuple[api.CapacityPreview, ...]:
        return tuple(
            _reading(target, 70 if target.model == "composer-2.5" else 15) for target in targets
        )

    monkeypatch.setattr(api, "preview_capacity", read)
    launch = Mock(
        return_value=DelegationResult(
            success=True, feedback="No findings.", mode=DelegationMode.HEADLESS
        )
    )
    monkeypatch.setattr(review_delegation_service, "delegate", launch)
    runner = CliRunner()
    result = runner.invoke(app, ["review", "implementation", "--capacity-preview", *_CANDIDATES])
    assert result.exit_code == 0, result.output
    approval = re.search(r"--capacity-plan\s+([a-f0-9]{24})", result.output)
    assert approval is not None
    assert "weekly" in result.output and "70.0%" in result.output
    assert "run consumption unknown" in result.output
    assert not (capacity_repo / ".wade").exists()
    launch.assert_not_called()

    argv = ["review", "implementation", "--capacity-plan", approval.group(1), *_CANDIDATES]
    result = runner.invoke(app, argv)
    assert result.exit_code == 0, result.output
    launch.assert_called_once()
    request = launch.call_args.args[0]
    assert request.mode is DelegationMode.HEADLESS
    assert request.model == "composer-2.5" and request.effort is None
    assert request.capacity_target.working_dir == capacity_repo.resolve()
    assert not (capacity_repo / ".wade" / "reviews").exists()

    (capacity_repo / "README.md").write_text("# Different change\n")
    result = runner.invoke(app, argv)
    assert result.exit_code == 1, result.output
    assert "no longer matches" in result.output
    launch.assert_called_once()


@pytest.mark.parametrize(
    "extra, error",
    [
        (["--ai", "grok"], "AI overrides"),
        (["--mode", "interactive"], "headless"),
        ([], "outside an active WADE session"),
    ],
)
def test_preview_respects_explicit_overrides_and_active_sessions(
    capacity_repo: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str], error: str
) -> None:
    (capacity_repo / ".wade" / "session").mkdir(parents=True)
    read = Mock()
    monkeypatch.setattr(api, "preview_capacity", read)
    result = CliRunner().invoke(
        app, ["review", "implementation", "--capacity-preview", *_CANDIDATES, *extra]
    )
    assert result.exit_code == 1, result.output
    assert error in " ".join(result.output.split())
    read.assert_not_called()
