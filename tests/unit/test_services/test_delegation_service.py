"""Tests for the generic delegation service."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import crossby.ai_tools  # noqa: F401 — triggers adapter auto-registration
import pytest

from wade.models.config import AICommandConfig
from wade.models.delegation import DelegationMode, DelegationRequest, DelegationResult
from wade.models.permission import PermissionMode
from wade.services.delegation_service import (
    TIMEOUT_CEILING,
    TIMEOUT_FLOOR,
    TOTAL_TIMEOUT_CAP,
    _delegate_headless,
    _delegate_interactive,
    _delegate_prompt,
    delegate,
    effective_timeout,
    extended_timeout,
    resolve_mode,
    scaled_timeout,
)
from wade.utils.runtime_env import CODEX_SANDBOX_ENV

# ---------------------------------------------------------------------------
# Mode resolution
# ---------------------------------------------------------------------------


class TestResolveMode:
    def test_defaults_to_prompt(self) -> None:
        cfg = AICommandConfig()
        assert resolve_mode(cfg) == DelegationMode.PROMPT

    def test_reads_mode_from_config(self) -> None:
        cfg = AICommandConfig(mode="headless")
        assert resolve_mode(cfg) == DelegationMode.HEADLESS

    def test_interactive_mode(self) -> None:
        cfg = AICommandConfig(mode="interactive")
        assert resolve_mode(cfg) == DelegationMode.INTERACTIVE

    def test_invalid_mode_defaults_to_prompt(self) -> None:
        cfg = AICommandConfig(mode="bad_value")
        assert resolve_mode(cfg) == DelegationMode.PROMPT

    def test_custom_default_no_config(self) -> None:
        cfg = AICommandConfig()
        assert resolve_mode(cfg, default=DelegationMode.INTERACTIVE) == DelegationMode.INTERACTIVE

    def test_config_mode_overrides_custom_default(self) -> None:
        cfg = AICommandConfig(mode="headless")
        assert resolve_mode(cfg, default=DelegationMode.INTERACTIVE) == DelegationMode.HEADLESS

    def test_invalid_mode_falls_back_to_custom_default(self) -> None:
        cfg = AICommandConfig(mode="bad_value")
        assert resolve_mode(cfg, default=DelegationMode.INTERACTIVE) == DelegationMode.INTERACTIVE


# ---------------------------------------------------------------------------
# Prompt mode
# ---------------------------------------------------------------------------


class TestDelegatePrompt:
    def test_returns_prompt_as_feedback(self) -> None:
        req = DelegationRequest(mode=DelegationMode.PROMPT, prompt="Review this plan.")
        result = delegate(req)
        assert result.success is True
        assert "Review this plan." in result.feedback
        assert result.mode == DelegationMode.PROMPT

    def test_prompt_mode_directly(self) -> None:
        req = DelegationRequest(mode=DelegationMode.PROMPT, prompt="Some prompt text")
        result = _delegate_prompt(req)
        assert result.success is True
        assert "Some prompt text" in result.feedback

    def test_prompt_mode_returns_raw_prompt(self) -> None:
        req = DelegationRequest(mode=DelegationMode.PROMPT, prompt="My prompt")
        result = _delegate_prompt(req)
        assert result.feedback == "My prompt"


# ---------------------------------------------------------------------------
# Headless mode
# ---------------------------------------------------------------------------


class TestDelegateHeadless:
    def test_unknown_tool_returns_failure(self) -> None:
        req = DelegationRequest(
            mode=DelegationMode.HEADLESS,
            prompt="Review code",
            ai_tool="nonexistent_tool",
        )
        result = _delegate_headless(req)
        assert result.success is False
        assert "Unknown AI tool" in result.feedback

    def test_tool_without_headless_returns_failure(self) -> None:
        req = DelegationRequest(
            mode=DelegationMode.HEADLESS,
            prompt="Review code",
            ai_tool="vscode",
        )
        result = _delegate_headless(req)
        assert result.success is False
        assert "does not support headless" in result.feedback

    def test_antigravity_ide_headless_returns_failure(self) -> None:
        """Antigravity IDE (GUI, launch-only) has no headless surface.

        crossby 0.10.2 reclassifies it as GUI (supports_headless=False); the
        delegation service must reject it with a clear error rather than trying
        to launch the desktop app non-interactively.
        """
        req = DelegationRequest(
            mode=DelegationMode.HEADLESS,
            prompt="Review code",
            ai_tool="antigravity",
        )
        result = _delegate_headless(req)
        assert result.success is False
        assert "antigravity" in result.feedback
        assert "does not support headless" in result.feedback


# ---------------------------------------------------------------------------
# Interactive mode
# ---------------------------------------------------------------------------


class TestDelegateInteractive:
    def test_unknown_tool_returns_failure(self) -> None:
        req = DelegationRequest(
            mode=DelegationMode.INTERACTIVE,
            prompt="Review code",
            ai_tool="nonexistent_tool",
        )
        result = _delegate_interactive(req)
        assert result.success is False
        assert "Unknown AI tool" in result.feedback

    @patch("wade.services.delegation_service.deliver_prompt_if_needed")
    @patch("wade.services.delegation_service.AbstractAITool.get")
    def test_successful_interactive_with_output_file(
        self,
        mock_get: MagicMock,
        mock_deliver: MagicMock,
        tmp_path: Path,
    ) -> None:
        # Set up mock adapter
        mock_adapter = MagicMock()
        mock_adapter.capabilities.return_value = MagicMock(
            blocks_until_exit=True,
            supports_headless=False,
        )
        mock_adapter.launch.return_value = 0
        mock_get.return_value = mock_adapter

        # Write output file as if the AI produced it
        output_file = tmp_path / "output.txt"
        mock_adapter.launch.side_effect = lambda **_kw: output_file.write_text("Review feedback")

        req = DelegationRequest(
            mode=DelegationMode.INTERACTIVE,
            prompt="Review",
            ai_tool="claude",
            output_file=output_file,
        )
        result = _delegate_interactive(req)
        assert result.success is True
        assert result.feedback == "Review feedback"

    @patch("wade.services.delegation_service.deliver_prompt_if_needed")
    @patch("wade.services.delegation_service.AbstractAITool.get")
    def test_interactive_no_output_file(
        self,
        mock_get: MagicMock,
        mock_deliver: MagicMock,
        tmp_path: Path,
    ) -> None:
        mock_adapter = MagicMock()
        mock_adapter.capabilities.return_value = MagicMock(blocks_until_exit=True)
        mock_adapter.launch.return_value = 0
        mock_get.return_value = mock_adapter

        output_file = tmp_path / "nonexistent.txt"
        req = DelegationRequest(
            mode=DelegationMode.INTERACTIVE,
            prompt="Review",
            ai_tool="claude",
            output_file=output_file,
        )
        result = _delegate_interactive(req)
        assert result.success is False
        assert "No output file" in result.feedback

    @patch("wade.services.delegation_service.prompts.confirm", return_value=False)
    @patch("wade.services.delegation_service.deliver_prompt_if_needed")
    @patch("wade.services.delegation_service.AbstractAITool.get")
    def test_nonblocking_human_decline_is_explicit_cancellation(
        self,
        mock_get: MagicMock,
        mock_deliver: MagicMock,
        mock_confirm: MagicMock,
        tmp_path: Path,
    ) -> None:
        adapter = mock_get.return_value
        adapter.capabilities.return_value = MagicMock(blocks_until_exit=False)
        result = _delegate_interactive(
            DelegationRequest(
                mode=DelegationMode.INTERACTIVE,
                prompt="Review",
                ai_tool="claude",
                output_file=tmp_path / "out.txt",
            )
        )
        adapter.launch.assert_called_once()
        mock_confirm.assert_called_once()
        assert result.cancelled is True
        assert result.never_launched is False
        assert result.success is False
        assert result.exit_code == 1

    @patch("wade.services.delegation_service.deliver_prompt_if_needed")
    @patch("wade.services.delegation_service.AbstractAITool.get")
    def test_interactive_permission_mode_is_forwarded(
        self,
        mock_get: MagicMock,
        mock_deliver: MagicMock,
        tmp_path: Path,
    ) -> None:
        mock_adapter = MagicMock()
        mock_adapter.capabilities.return_value = MagicMock(blocks_until_exit=True)
        mock_adapter.launch.side_effect = lambda **_kw: (tmp_path / "out.txt").write_text("ok")
        mock_get.return_value = mock_adapter

        output_file = tmp_path / "out.txt"
        req = DelegationRequest(
            mode=DelegationMode.INTERACTIVE,
            prompt="Review",
            ai_tool="claude",
            output_file=output_file,
            permission_mode=PermissionMode.YOLO,
        )
        result = _delegate_interactive(req)
        assert result.success is True
        # permission_mode=yolo maps to the crossby autonomy triplet.
        kwargs = mock_adapter.launch.call_args.kwargs
        assert kwargs["yolo"] is True
        assert kwargs["auto"] is False
        assert kwargs["accept_edits"] is False


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------


class TestDelegateDispatch:
    def test_dispatches_prompt(self) -> None:
        req = DelegationRequest(mode=DelegationMode.PROMPT, prompt="text")
        result = delegate(req)
        assert result.mode == DelegationMode.PROMPT
        assert result.success is True

    def test_dispatches_headless_unknown_tool(self) -> None:
        req = DelegationRequest(mode=DelegationMode.HEADLESS, prompt="text", ai_tool="bad")
        result = delegate(req)
        assert result.mode == DelegationMode.HEADLESS
        assert result.success is False


# ---------------------------------------------------------------------------
# Timeout scaling + retry helpers (#366)
# ---------------------------------------------------------------------------


class TestScaledTimeout:
    def test_floor_for_tiny_payload(self) -> None:
        assert scaled_timeout(0) == TIMEOUT_FLOOR
        assert scaled_timeout(50) == TIMEOUT_FLOOR

    def test_ceiling_for_huge_payload(self) -> None:
        assert scaled_timeout(10_000_000) == TIMEOUT_CEILING

    def test_mid_value_for_large_diff(self) -> None:
        # ~40 KB (~800-line) prompt adds ~300s over the floor.
        assert scaled_timeout(40_000) == 900

    def test_effort_increases_budget(self) -> None:
        """The same payload gets a larger budget at high effort than low (#363 repro)."""
        low = scaled_timeout(40_000, "low")
        high = scaled_timeout(40_000, "high")
        assert high > low
        assert low == 900  # unknown/low effort → multiplier 1.0

    def test_effort_still_bounded_by_ceiling(self) -> None:
        assert scaled_timeout(10_000_000, "high") == TIMEOUT_CEILING


class TestEffectiveTimeout:
    def test_configured_value_bypasses_scaling(self) -> None:
        """An explicit ai.<cmd>.timeout is honored verbatim regardless of size/effort."""
        assert effective_timeout("x" * 100_000, 300, "high") == 300

    def test_scales_from_prompt_when_unset(self) -> None:
        prompt = "x" * 40_000
        assert effective_timeout(prompt, None, None) == scaled_timeout(40_000, None)

    def test_scales_with_effort_when_unset(self) -> None:
        prompt = "x" * 40_000
        assert effective_timeout(prompt, None, "high") > effective_timeout(prompt, None, "low")


class TestExtendedTimeout:
    def test_sum_never_exceeds_total_cap(self) -> None:
        for t in [600, 900, 960, 1200, 1500, 2000]:
            assert t + extended_timeout(t) <= TOTAL_TIMEOUT_CAP

    def test_meaningful_extension_below_cap(self) -> None:
        # 600 * 1.5 = 900, sum 1500 <= TOTAL_TIMEOUT_CAP.
        assert extended_timeout(600) == 900

    def test_zero_when_at_or_over_cap(self) -> None:
        assert extended_timeout(TOTAL_TIMEOUT_CAP) == 0
        assert extended_timeout(TOTAL_TIMEOUT_CAP + 500) == 0

    def test_retry_always_longer_than_first_attempt(self) -> None:
        """#366 review: a scaled first attempt must never get a same-or-shorter retry.

        Every real first attempt is a scaled/floor/ceiling-bounded value in
        [TIMEOUT_FLOOR, TIMEOUT_CEILING] — the cap must accommodate the full
        multiplier across that whole range, not just below its midpoint.
        """
        for t in range(TIMEOUT_FLOOR, TIMEOUT_CEILING + 1, 50):
            retry = extended_timeout(t)
            assert retry > t, f"extended_timeout({t}) == {retry}, not longer than {t}"
            assert retry == round(t * 1.5)


# ---------------------------------------------------------------------------
# Never-launched classification + the shared parent-sandbox check (#480)
# ---------------------------------------------------------------------------


class TestNeverLaunchedClassification:
    """Distinguish "never started" from "started and failed".

    The headless path is covered first because it is the default for reviews —
    this repo configures ``mode: headless`` for ``deps``, ``review_plan`` and
    ``review_implementation``, and the receipt gate excludes ``PROMPT`` outright.
    Fixing only the interactive path would land the change on code the reviews
    never execute.
    """

    def test_missing_tool_never_launched(self) -> None:
        result = _delegate_headless(
            DelegationRequest(mode=DelegationMode.HEADLESS, prompt="p", ai_tool=None)
        )
        assert result.never_launched is True

    def test_unknown_tool_never_launched(self) -> None:
        result = _delegate_headless(
            DelegationRequest(mode=DelegationMode.HEADLESS, prompt="p", ai_tool="nonexistent_tool")
        )
        assert result.never_launched is True

    def test_capability_rejection_never_launched(self) -> None:
        result = _delegate_headless(
            DelegationRequest(mode=DelegationMode.HEADLESS, prompt="p", ai_tool="vscode")
        )
        assert result.never_launched is True

    def test_interactive_launch_failure_never_launched(self) -> None:
        adapter = MagicMock()
        adapter.launch.side_effect = OSError("Operation not permitted")
        with patch("crossby.ai_tools.AbstractAITool.get", return_value=adapter):
            result = _delegate_interactive(
                DelegationRequest(mode=DelegationMode.INTERACTIVE, prompt="p", ai_tool="claude")
            )
        assert result.never_launched is True

    def test_interactive_prompt_delivery_failure_never_launched(self) -> None:
        """Clipboard fallback runs before the spawn, so its failure started nothing."""
        adapter = MagicMock()
        with (
            patch("crossby.ai_tools.AbstractAITool.get", return_value=adapter),
            patch(
                "wade.services.delegation_service.deliver_prompt_if_needed",
                side_effect=subprocess.CalledProcessError(1, ["pbcopy"]),
            ),
        ):
            result = _delegate_interactive(
                DelegationRequest(mode=DelegationMode.INTERACTIVE, prompt="p", ai_tool="claude")
            )
        assert result.never_launched is True
        adapter.launch.assert_not_called()

    def test_interactive_temp_directory_failure_never_launched(self) -> None:
        """Output-path setup is before the spawn and must not escape as a traceback."""
        adapter = MagicMock()
        with (
            patch("crossby.ai_tools.AbstractAITool.get", return_value=adapter),
            patch(
                "wade.services.delegation_service.tempfile.mkdtemp",
                side_effect=PermissionError("read-only temp directory"),
            ),
        ):
            result = _delegate_interactive(
                DelegationRequest(mode=DelegationMode.INTERACTIVE, prompt="p", ai_tool="claude")
            )

        assert result.success is False
        assert result.never_launched is True
        adapter.launch.assert_not_called()

    def test_interactive_output_parent_failure_never_launched(self, tmp_path: Path) -> None:
        """A requested output directory is another pre-launch filesystem boundary."""
        adapter = MagicMock()
        output_file = tmp_path / "locked" / "out.txt"
        with (
            patch("crossby.ai_tools.AbstractAITool.get", return_value=adapter),
            patch.object(Path, "mkdir", side_effect=PermissionError("read-only directory")),
        ):
            result = _delegate_interactive(
                DelegationRequest(
                    mode=DelegationMode.INTERACTIVE,
                    prompt="p",
                    ai_tool="claude",
                    output_file=output_file,
                )
            )

        assert result.success is False
        assert result.never_launched is True
        adapter.launch.assert_not_called()

    def test_interactive_nonzero_exit_from_a_blocking_adapter_did_launch(self) -> None:
        """A blocking adapter raises only *after* the session ran and failed.

        ``adapter.launch`` blocks until the child exits, so an adapter that
        checks the exit status raises ``CalledProcessError`` from a reviewer that
        very much started. Reporting that as never-launched would record an
        ``UNATTEMPTED`` outcome and offer sandbox-relaunch advice for a session
        the user watched run.
        """
        adapter = MagicMock()
        adapter.launch.side_effect = subprocess.CalledProcessError(3, ["claude"])
        with patch("crossby.ai_tools.AbstractAITool.get", return_value=adapter):
            result = _delegate_interactive(
                DelegationRequest(mode=DelegationMode.INTERACTIVE, prompt="p", ai_tool="claude")
            )
        assert result.success is False
        assert result.never_launched is False
        assert "after launch" in result.feedback

    def test_interactive_launch_timeout_did_launch(self) -> None:
        """``TimeoutExpired`` likewise carries a child that was created."""
        adapter = MagicMock()
        adapter.launch.side_effect = subprocess.TimeoutExpired(cmd=["claude"], timeout=1)
        with patch("crossby.ai_tools.AbstractAITool.get", return_value=adapter):
            result = _delegate_interactive(
                DelegationRequest(mode=DelegationMode.INTERACTIVE, prompt="p", ai_tool="claude")
            )
        assert result.never_launched is False

    def test_interactive_failure_after_launch_did_launch(self, tmp_path: Path) -> None:
        """An output file that cannot be read is not a launch failure.

        The launch and the post-session read share one exception handler, so
        without the explicit launch-boundary split a session that ran to
        completion and then lost its output would be reported as never started.
        """
        adapter = MagicMock()
        adapter.capabilities.return_value = MagicMock(blocks_until_exit=True)
        output_file = tmp_path / "out.txt"
        output_file.write_text("findings")
        with (
            patch("crossby.ai_tools.AbstractAITool.get", return_value=adapter),
            patch.object(Path, "read_text", side_effect=OSError("Permission denied")),
        ):
            result = _delegate_interactive(
                DelegationRequest(
                    mode=DelegationMode.INTERACTIVE,
                    prompt="p",
                    ai_tool="claude",
                    output_file=output_file,
                )
            )
        assert result.success is False
        assert result.never_launched is False


class TestSharedParentSandboxCheck:
    """One check in ``delegate()`` covers every operation that funnels through it."""

    @staticmethod
    def _sandboxed_request(operation: str, relaunch_command: str) -> DelegationRequest:
        return DelegationRequest(
            mode=DelegationMode.HEADLESS,
            prompt="p",
            ai_tool="claude",
            sandbox=False,
            operation=operation,
            relaunch_command=relaunch_command,
        )

    @pytest.mark.parametrize(
        ("operation", "relaunch"),
        [
            ("the implementation review", "wade review implementation"),
            # The two commands with a required positional operand carry it —
            # see review_delegation_service._relaunch_command.
            ("the plan review", "wade review plan docs/plan.md"),
            ("the batch review", "wade review batch 42"),
            ("the dependency analysis", "wade task deps 12 13"),
        ],
    )
    def test_each_operation_gets_its_own_relaunch_command(
        self,
        monkeypatch: pytest.MonkeyPatch,
        operation: str,
        relaunch: str,
    ) -> None:
        """Centralising the check must not flatten the remediation into generic advice."""
        monkeypatch.setenv(CODEX_SANDBOX_ENV, "seatbelt")
        adapter = MagicMock()
        adapter.capabilities.return_value = MagicMock(
            supports_headless=True,
            headless_flag="--print",
        )
        adapter.build_launch_command.return_value = ["claude", "--print"]
        with (
            patch("crossby.ai_tools.AbstractAITool.get", return_value=adapter),
            patch(
                "wade.services.delegation_service._run_headless_once",
                side_effect=lambda adapter, request, before_launch: (
                    before_launch(),
                    DelegationResult(success=True, feedback="ok", mode=DelegationMode.HEADLESS),
                )[1],
            ),
            patch("wade.ui.console.console") as mock_console,
        ):
            result = delegate(self._sandboxed_request(operation, relaunch))

        assert operation in str(mock_console.warn.call_args_list)
        mock_console.detail.assert_any_call(relaunch, markup=False)
        assert result.launch_attempted is True
        assert result.inherited_sandbox_profile_mismatch is True

    def test_an_unlaunchable_tool_does_not_get_sandbox_remediation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Relaunching cannot repair a tool lookup failure before any process exists."""
        monkeypatch.setenv(CODEX_SANDBOX_ENV, "seatbelt")
        request = self._sandboxed_request("the implementation review", "wade review implementation")
        request.ai_tool = "nonexistent_tool"
        with patch("wade.ui.console.console") as mock_console:
            result = delegate(request)

        assert result.never_launched is True
        assert result.launch_attempted is False
        assert result.inherited_sandbox_profile_mismatch is False
        assert mock_console.warn.call_count == 0
        mock_console.detail.assert_not_called()

    def test_an_unknown_parent_assessment_stays_silent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(CODEX_SANDBOX_ENV, raising=False)
        # The assertion is about the parent-runtime advisory, not whether a
        # configured CLI is installed.  Keep this unit test hermetic: letting
        # the normal headless path run here launches a real tool whenever the
        # assessment is UNKNOWN.
        with (
            patch("wade.ui.console.console") as mock_console,
            patch(
                "wade.services.delegation_service._delegate_headless",
                return_value=DelegationResult(
                    success=True,
                    feedback="ok",
                    mode=DelegationMode.HEADLESS,
                ),
            ),
        ):
            delegate(
                self._sandboxed_request("the implementation review", "wade review implementation")
            )

        assert mock_console.warn.call_count == 0

    def test_a_sandboxed_request_inside_a_sandbox_is_no_mismatch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing was promised that the boundary takes away."""
        monkeypatch.setenv(CODEX_SANDBOX_ENV, "seatbelt")
        request = DelegationRequest(
            mode=DelegationMode.HEADLESS,
            prompt="p",
            ai_tool="nonexistent_tool",
            sandbox=True,
            operation="the implementation review",
            relaunch_command="wade review implementation",
        )
        with patch("wade.ui.console.console") as mock_console:
            result = delegate(request)

        assert mock_console.warn.call_count == 0
        assert result.inherited_sandbox_profile_mismatch is False

    def test_prompt_mode_never_reaches_the_check(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Prompt mode starts no runtime, so no boundary applies to it."""
        monkeypatch.setenv(CODEX_SANDBOX_ENV, "seatbelt")
        with patch("wade.ui.console.console") as mock_console:
            result = delegate(
                DelegationRequest(mode=DelegationMode.PROMPT, prompt="p", sandbox=False)
            )

        assert result.success is True
        assert mock_console.warn.call_count == 0
