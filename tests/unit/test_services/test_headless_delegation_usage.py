"""Contracts at WADE's public Crossby headless boundary."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from crossby import api
from crossby.ai_tools import AbstractAITool, HeadlessPreflightError, HeadlessTransportError
from crossby.models.ai import (
    AIToolID,
    EffortLevel,
    HeadlessEvent,
    HeadlessEventKind,
    HeadlessSessionRequest,
    HeadlessSessionResult,
    HeadlessTerminalStatus,
    TokenUsage,
)

from wade.models.config import WADE_BASE_ALLOWLIST_PATTERN
from wade.models.delegation import (
    DelegationMode,
    DelegationRequest,
    DelegationResult,
    DelegationUsageAttempt,
)
from wade.models.permission import PermissionMode
from wade.services.delegation_service import _delegate_headless, delegate, extended_timeout
from wade.services.delegation_usage import combine_attempt_usage, usage_summary
from wade.services.review_delegation_service import _require_review_assessment


def native_result(
    status: HeadlessTerminalStatus = HeadlessTerminalStatus.SUCCEEDED,
    usage: TokenUsage | None = None,
) -> HeadlessSessionResult:
    return HeadlessSessionResult(
        tool=AIToolID.CLAUDE,
        version="2.1.332",
        status=status,
        events=(
            HeadlessEvent(sequence=1, kind=HeadlessEventKind.TERMINAL, terminal_status=status),
        ),
        final_text="No findings." if status is HeadlessTerminalStatus.SUCCEEDED else None,
        exit_code=0 if status is HeadlessTerminalStatus.SUCCEEDED else 1,
        usage=usage,
        session_id="native-session",
        duration_seconds=1,
    )


@pytest.fixture
def adapter() -> MagicMock:
    result = MagicMock()
    result.capabilities.return_value = AbstractAITool.get(AIToolID.CLAUDE).capabilities()
    return result


def run_results(adapter: MagicMock, results: list[HeadlessSessionResult | Exception]) -> None:
    pending = iter(results)

    def run(
        request: HeadlessSessionRequest,
        *,
        event_handler: Callable[[HeadlessEvent], None],
    ) -> HeadlessSessionResult:
        result = next(pending)
        if isinstance(result, HeadlessPreflightError):
            raise result
        event_handler(HeadlessEvent(sequence=1, kind=HeadlessEventKind.STARTED))
        # Streaming usage snapshots must not be added to the final envelope.
        event_handler(HeadlessEvent(sequence=2, kind=HeadlessEventKind.USAGE))
        if isinstance(result, Exception):
            raise result
        return result

    adapter.run_headless_session.side_effect = run


def delegate_with(adapter: MagicMock, **kwargs: object) -> DelegationResult:
    with patch("wade.services.delegation_service.AbstractAITool.get", return_value=adapter):
        return _delegate_headless(
            DelegationRequest(
                mode=DelegationMode.HEADLESS, prompt="Review safely.", ai_tool="claude", **kwargs
            )
        )


@pytest.mark.parametrize("mode", list(PermissionMode))
def test_portable_request_preserves_configuration_without_autonomy(
    adapter: MagicMock, tmp_path: Path, mode: PermissionMode
) -> None:
    run_results(adapter, [native_result(usage=TokenUsage(input_tokens=9, output_tokens=0))])
    result = delegate_with(
        adapter,
        model="haiku",
        effort="high",
        cwd=tmp_path,
        sandbox=False,
        permission_mode=mode,
        timeout=43,
        explicit_timeout=True,
        allowed_commands=[WADE_BASE_ALLOWLIST_PATTERN, "git status"],
        trusted_dirs=[str(tmp_path), str(tmp_path / "extra")],
    )
    request = adapter.run_headless_session.call_args.args[0]
    assert request.prompt == "Review safely."
    assert request.working_dir == tmp_path
    assert request.model == "haiku" and request.effort is EffortLevel.HIGH
    # Claude has no OS sandbox toggle; True accepts its tool-managed posture.
    assert request.sandbox is True and request.timeout_seconds == 43
    assert request.resume_id is None
    assert request.command_policy.allowed_commands == ("git status",)
    assert tmp_path / "extra" in request.trusted_dirs
    assert result.success and result.feedback == "No findings."
    assert result.usage == TokenUsage(input_tokens=9, output_tokens=0)
    assert result.usage_attempts[0].session_id == "native-session"
    adapter.build_launch_command.assert_not_called()


def test_timeout_retry_counts_each_native_envelope_once(adapter: MagicMock) -> None:
    run_results(
        adapter,
        [
            native_result(HeadlessTerminalStatus.TIMED_OUT, TokenUsage(input_tokens=7)),
            native_result(usage=TokenUsage(input_tokens=11, output_tokens=0)),
        ],
    )
    result = delegate_with(adapter, timeout=600)
    assert result.success and not result.timed_out
    assert result.usage is not None
    assert result.usage.input_tokens == 18 and result.usage.output_tokens == 0
    assert [attempt.attempt for attempt in result.usage_attempts] == [1, 2]
    assert [
        call.args[0].timeout_seconds for call in adapter.run_headless_session.call_args_list
    ] == [600, extended_timeout(600)]
    assert all(
        call.args[0].resume_id is None for call in adapter.run_headless_session.call_args_list
    )


def test_shared_history_records_native_retries_once_across_worktrees(
    adapter: MagicMock, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_git_repo.parent / "usage"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_git_repo.parent / "usage"))
    linked = tmp_git_repo.parent / "linked"
    subprocess.run(
        ["git", "worktree", "add", "--detach", str(linked)],
        cwd=tmp_git_repo,
        check=True,
        capture_output=True,
    )
    now = datetime.now(UTC)
    nested = api.UsageAttempt(
        attempt_id="magoo:nested-fixture",
        app="magoo",
        workflow="magoo.review.reviewer",
        project=linked.resolve(),
        tool=AIToolID.CLAUDE,
        started_at=now,
        finished_at=now,
        outcome="succeeded",
        usage=api.RunUsage(source="fixture", scope="invocation", input_tokens=2),
    )
    api.record_usage_attempt(nested)
    run_results(
        adapter,
        [
            native_result(HeadlessTerminalStatus.TIMED_OUT, TokenUsage(input_tokens=0)),
            native_result(),
        ],
    )
    result = delegate_with(adapter, cwd=linked, model="opus")
    rows = api.query_usage_attempts(project=tmp_git_repo).attempts
    assert len(rows) == 3
    wade = {row.attempt_id: row for row in rows if row.app == "wade"}
    first, second = (wade[item.provider_attempt_id] for item in result.usage_attempts)
    assert (
        first.outcome == "timed_out" and first.usage is not None and first.usage.input_tokens == 0
    )
    assert second.outcome == "succeeded" and second.usage is None
    assert first.working_dir == second.working_dir == linked.resolve()
    assert first.project == second.project == tmp_git_repo.resolve()
    assert len({first.attempt_id, second.attempt_id}) == 2


def test_capacity_loss_blocks_retry_and_keeps_first_attempt(
    adapter: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = api.CapacityTarget(tool=AIToolID.CLAUDE, model="opus", working_dir=tmp_path)
    window = api.CapacityWindow(
        reading=api.QuotaWindow(name="Included"),
        pool_key="fixture",
        window_id="fixture-week",
        account_verified=True,
        stable_pool=True,
        can_measure_account_delta=True,
        remaining_percent=70,
    )
    available = api.CapacityPreview(target=target, status="available", windows=(window,))
    unavailable = api.CapacityPreview(target=target, status="stale")
    readings = iter([available, unavailable, unavailable])
    monkeypatch.setattr(api, "preview_capacity", lambda *args, **kwargs: (next(readings),))
    run_results(
        adapter, [native_result(HeadlessTerminalStatus.TIMED_OUT, TokenUsage(input_tokens=7))]
    )
    result = delegate_with(adapter, cwd=tmp_path, model="opus", capacity_target=target)
    assert not result.success and result.timed_out and not result.never_launched
    assert "new capacity preview" in result.feedback
    assert result.usage is not None and result.usage.input_tokens == 7
    assert len(result.usage_attempts) == 1
    adapter.run_headless_session.assert_called_once()


@pytest.mark.parametrize(
    "tool, native_sandbox",
    [
        (AIToolID.CLAUDE, True),
        (AIToolID.COPILOT, True),
        (AIToolID.ANTIGRAVITY_CLI, True),
        (AIToolID.OPENCODE, True),
        (AIToolID.CODEX, False),
        (AIToolID.CURSOR, False),
        (AIToolID.GROK, False),
    ],
)
def test_unrestricted_profile_maps_only_equivalent_tool_managed_posture(
    adapter: MagicMock, tool: AIToolID, native_sandbox: bool
) -> None:
    adapter.capabilities.return_value = AbstractAITool.get(tool).capabilities()
    run_results(adapter, [native_result()])
    result = delegate_with(adapter, sandbox=False)
    assert result.success
    assert adapter.run_headless_session.call_args.args[0].sandbox is native_sandbox
    assert adapter.run_headless_session.call_args.args[0].network_access is (tool is AIToolID.CODEX)


def test_explicit_timeout_never_retries_and_retains_partial_usage(adapter: MagicMock) -> None:
    run_results(
        adapter, [native_result(HeadlessTerminalStatus.TIMED_OUT, TokenUsage(output_tokens=5))]
    )
    result = delegate_with(adapter, timeout=2, explicit_timeout=True)
    assert not result.success and result.timed_out and not result.never_launched
    assert result.usage is not None and result.usage.output_tokens == 5
    assert result.feedback == "<no output before the budget elapsed>"
    adapter.run_headless_session.assert_called_once()


def test_retry_announces_parent_boundary_once(adapter: MagicMock) -> None:
    run_results(adapter, [native_result(HeadlessTerminalStatus.TIMED_OUT), native_result()])
    with (
        patch("wade.services.delegation_service.AbstractAITool.get", return_value=adapter),
        patch("wade.services.delegation_service._warn_on_inherited_sandbox") as warn,
    ):
        result = delegate(
            DelegationRequest(mode=DelegationMode.HEADLESS, prompt="Review", ai_tool="claude")
        )
    assert result.success and result.launch_attempted
    warn.assert_called_once()


@pytest.mark.parametrize("started", [False, True])
def test_transport_failure_uses_actual_launch_boundary(adapter: MagicMock, started: bool) -> None:
    error = HeadlessTransportError(
        "Runtime stopped",
        tool_id=AIToolID.CLAUDE,
        capability=adapter.capabilities().headless,
        partial_result=native_result(HeadlessTerminalStatus.FAILED, TokenUsage(input_tokens=3)),
    )
    if started:
        run_results(adapter, [error])
    else:
        adapter.run_headless_session.side_effect = error
    with patch("wade.services.delegation_service.save_usage_receipt"):
        result = delegate_with(adapter)
    assert not result.success and not result.timed_out
    assert result.never_launched is not started
    assert len(result.usage_attempts) == int(started)
    adapter.run_headless_session.assert_called_once()


def test_preflight_after_timeout_keeps_attempt_accounting(adapter: MagicMock) -> None:
    error = HeadlessPreflightError(
        "Unsupported requirement",
        tool_id=AIToolID.CLAUDE,
        capability=adapter.capabilities().headless,
    )
    run_results(
        adapter,
        [native_result(HeadlessTerminalStatus.TIMED_OUT, TokenUsage(input_tokens=7)), error],
    )
    result = delegate_with(adapter)
    assert not result.success and result.timed_out and not result.never_launched
    assert result.usage is not None and result.usage.input_tokens == 7
    assert len(result.usage_attempts) == 1


@pytest.mark.parametrize(
    "retry_status", [HeadlessTerminalStatus.TIMED_OUT, HeadlessTerminalStatus.FAILED]
)
def test_failed_retry_preserves_timeout_classification_and_both_usage_envelopes(
    adapter: MagicMock, retry_status: HeadlessTerminalStatus
) -> None:
    run_results(
        adapter,
        [
            native_result(HeadlessTerminalStatus.TIMED_OUT, TokenUsage(input_tokens=7)),
            native_result(retry_status, TokenUsage(input_tokens=5)),
        ],
    )
    result = delegate_with(adapter)
    assert not result.success and result.timed_out and not result.never_launched
    assert result.usage is not None and result.usage.input_tokens == 12
    assert [row.status for row in result.usage_attempts] == ["timed_out", retry_status.value]
    assert adapter.run_headless_session.call_count == 2


def test_timeout_then_retry_spawn_failure_keeps_only_launched_attempt(adapter: MagicMock) -> None:
    count = 0

    def run(request: HeadlessSessionRequest, *, event_handler: Callable) -> HeadlessSessionResult:
        nonlocal count
        count += 1
        if count == 1:
            event_handler(HeadlessEvent(sequence=1, kind=HeadlessEventKind.STARTED))
            return native_result(HeadlessTerminalStatus.TIMED_OUT, TokenUsage(input_tokens=7))
        raise HeadlessTransportError(
            "The managed headless transport could not start the native CLI.",
            tool_id=AIToolID.CLAUDE,
            capability=adapter.capabilities().headless,
            partial_result=native_result(HeadlessTerminalStatus.FAILED),
        )

    adapter.run_headless_session.side_effect = run
    result = delegate_with(adapter)
    assert not result.success and result.timed_out and not result.never_launched
    assert result.usage is not None and result.usage.input_tokens == 7
    assert len(result.usage_attempts) == 1 and count == 2


@pytest.mark.parametrize("has_diagnostic", [False, True])
def test_empty_retry_timeout_retains_prior_safe_partial_feedback(
    adapter: MagicMock, has_diagnostic: bool
) -> None:
    first = native_result(HeadlessTerminalStatus.TIMED_OUT).model_copy(
        update={"final_text": "Partial assessment: inspect the parser."}
    )
    final = native_result(HeadlessTerminalStatus.TIMED_OUT).model_copy(
        update={"warnings": ("Native deadline elapsed.",) if has_diagnostic else ()}
    )
    run_results(adapter, [first, final])
    with patch("wade.services.delegation_service.logger") as logger:
        result = delegate_with(adapter)
    assert result.timed_out and not result.success
    expected = "Partial assessment: inspect the parser."
    if has_diagnostic:
        expected += "\n\nNative deadline elapsed."
    assert result.feedback == expected
    logger.warning.assert_any_call(
        "delegation.headless_timeout", tool="claude", timeout=900, retried=True
    )


def test_preflight_failure_is_unattempted(adapter: MagicMock) -> None:
    run_results(
        adapter,
        [
            HeadlessPreflightError(
                "Command policy unsupported",
                tool_id=AIToolID.CLAUDE,
                capability=adapter.capabilities().headless,
            )
        ],
    )
    result = delegate_with(adapter, allowed_commands=["git status"])
    assert not result.success and result.never_launched
    assert result.usage is None and result.usage_attempts == ()
    assert "unsupported" in result.feedback


@pytest.mark.parametrize("transport_failure", [False, True])
def test_public_result_distinguishes_spawn_attempt_from_started_child(
    adapter: MagicMock, transport_failure: bool
) -> None:
    if transport_failure:
        error = HeadlessTransportError(
            "The managed headless transport could not start the native CLI.",
            tool_id=AIToolID.CLAUDE,
            capability=adapter.capabilities().headless,
            partial_result=native_result(HeadlessTerminalStatus.FAILED),
        )
    else:
        error = HeadlessPreflightError(
            "Unsupported version",
            tool_id=AIToolID.CLAUDE,
            capability=adapter.capabilities().headless,
        )
    adapter.run_headless_session.side_effect = error
    with (
        patch("wade.services.delegation_service.AbstractAITool.get", return_value=adapter),
        patch("wade.services.delegation_service._warn_on_inherited_sandbox") as warn,
    ):
        result = delegate(
            DelegationRequest(mode=DelegationMode.HEADLESS, prompt="Review", ai_tool="claude")
        )
    assert not result.success and result.never_launched
    assert result.launch_attempted is transport_failure
    assert result.usage_attempts == () and result.usage is None
    assert warn.call_count == int(transport_failure)


@pytest.mark.parametrize(
    "status",
    [
        HeadlessTerminalStatus.FAILED,
        HeadlessTerminalStatus.INVALID_OUTPUT,
        HeadlessTerminalStatus.CANCELLED,
    ],
)
def test_failed_empty_or_malformed_result_never_certifies_review(
    adapter: MagicMock, status: HeadlessTerminalStatus
) -> None:
    run_results(adapter, [native_result(status, TokenUsage(input_tokens=0))])
    result = _require_review_assessment(delegate_with(adapter))
    assert not result.success and not result.never_launched
    assert result.cancelled is (status is HeadlessTerminalStatus.CANCELLED)
    assert result.usage is not None and result.usage.input_tokens == 0
    adapter.run_headless_session.assert_called_once()


def test_failure_keeps_bounded_diagnostics_and_assessment(adapter: MagicMock) -> None:
    run_results(
        adapter,
        [
            native_result(HeadlessTerminalStatus.FAILED).model_copy(
                update={"final_text": "Partial assessment", "warnings": ("x" * 8000,)}
            )
        ],
    )
    result = delegate_with(adapter)
    assert "Partial assessment" in result.feedback
    assert "Native diagnostics (truncated):" in result.feedback
    assert len(result.feedback) < 4100


def test_unknown_usage_does_not_become_zero(adapter: MagicMock) -> None:
    run_results(adapter, [native_result()])
    result = delegate_with(adapter)
    assert result.usage is None and result.usage_attempts[0].usage is None
    assert usage_summary(result) is None


def test_partial_coverage_and_zero_are_explicit() -> None:
    attempts = (
        DelegationUsageAttempt(attempt=1, status="timed_out"),
        DelegationUsageAttempt(attempt=2, status="succeeded", usage=TokenUsage(input_tokens=0)),
    )
    usage = combine_attempt_usage(attempts)
    assert usage is not None and usage.input_tokens == 0 and usage.output_tokens is None
    assert usage.total_tokens is None
    result = DelegationResult(
        success=True,
        feedback="OK",
        mode=DelegationMode.HEADLESS,
        usage=usage,
        usage_attempts=attempts,
    )
    assert usage_summary(result) == "Reported usage (1/2 attempts): input_tokens=0"
