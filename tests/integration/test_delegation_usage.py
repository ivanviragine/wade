"""Accounting survives disposable worktree cleanup without becoming review evidence."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from crossby.models.ai import TokenUsage

from wade.models.delegation import (
    DelegationMode,
    DelegationRequest,
    DelegationResult,
    DelegationUsageAttempt,
)
from wade.services.delegation_usage import save_usage_receipt


def test_receipt_survives_worktree_cleanup_and_replaces_same_operation(tmp_git_repo: Path) -> None:
    worktree = tmp_git_repo.parent / "analysis"
    subprocess.run(
        ["git", "worktree", "add", "--detach", str(worktree)],
        cwd=tmp_git_repo,
        capture_output=True,
        check=True,
    )
    request = DelegationRequest(
        mode=DelegationMode.HEADLESS,
        prompt="PRIVATE PROMPT",
        ai_tool="claude",
        cwd=worktree,
        invocation_id="deps-attempt",
    )
    attempt = DelegationUsageAttempt(
        attempt=1, status="timed_out", usage=TokenUsage(input_tokens=4)
    )
    result = DelegationResult(
        success=False,
        feedback="PRIVATE OUTPUT",
        timed_out=True,
        mode=DelegationMode.HEADLESS,
        usage=attempt.usage,
        usage_attempts=(attempt,),
    )
    path = save_usage_receipt(request, result)
    assert path is not None
    assert path.is_relative_to(tmp_git_repo / ".git")
    second = attempt.model_copy(update={"attempt": 2, "status": "succeeded"})
    result = result.model_copy(
        update={
            "success": True,
            "timed_out": False,
            "usage": TokenUsage(input_tokens=8),
            "usage_attempts": (attempt, second),
        }
    )
    assert save_usage_receipt(request, result) == path
    assert len(list(path.parent.glob("*.json"))) == 1
    subprocess.run(
        ["git", "worktree", "remove", str(worktree)],
        cwd=tmp_git_repo,
        capture_output=True,
        check=True,
    )
    payload = json.loads(path.read_text())
    assert payload["usage"]["input_tokens"] == 8
    assert [row["attempt"] for row in payload["attempts"]] == [1, 2]
    assert payload["success"] is True and payload["timed_out"] is False
    assert "PRIVATE" not in path.read_text()


def test_unknown_usage_is_persisted_as_unavailable(tmp_git_repo: Path) -> None:
    request = DelegationRequest(
        mode=DelegationMode.HEADLESS, prompt="p", cwd=tmp_git_repo, invocation_id="unknown"
    )
    result = DelegationResult(
        success=True,
        feedback="OK",
        mode=DelegationMode.HEADLESS,
        usage_attempts=(DelegationUsageAttempt(attempt=1, status="succeeded"),),
    )
    path = save_usage_receipt(request, result)
    assert path is not None
    payload = json.loads(path.read_text())
    assert payload["usage"] is None and payload["attempts"][0]["usage"] is None


def test_unsafe_receipt_storage_cannot_follow_symlink(tmp_git_repo: Path) -> None:
    outside = tmp_git_repo.parent / "outside"
    outside.mkdir()
    (tmp_git_repo / ".git" / ".wade").symlink_to(outside, target_is_directory=True)
    request = DelegationRequest(
        mode=DelegationMode.HEADLESS, prompt="p", cwd=tmp_git_repo, invocation_id="unsafe"
    )
    result = DelegationResult(
        success=True,
        feedback="OK",
        mode=DelegationMode.HEADLESS,
        usage_attempts=(DelegationUsageAttempt(attempt=1, status="succeeded"),),
    )
    assert save_usage_receipt(request, result) is None
    assert list(outside.iterdir()) == []


def test_storage_failure_does_not_change_review_success(tmp_git_repo: Path) -> None:
    request = DelegationRequest(
        mode=DelegationMode.HEADLESS, prompt="p", cwd=tmp_git_repo, invocation_id="unwritable"
    )
    result = DelegationResult(
        success=True,
        feedback="OK",
        mode=DelegationMode.HEADLESS,
        usage_attempts=(DelegationUsageAttempt(attempt=1, status="succeeded"),),
    )
    with patch(
        "wade.services.delegation_usage.atomic_write_state_file",
        side_effect=PermissionError("locked"),
    ):
        assert save_usage_receipt(request, result) is None
    assert result.success
