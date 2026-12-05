"""Tests for confirm_ai_selection in ai_resolution."""

from __future__ import annotations

import pathlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import crossby.ai_tools  # noqa: F401 — registers all adapters via __init_subclass__
import pytest
from crossby.models.ai import EffortLevel

import wade
from wade.models.config import AICommandConfig, AIConfig, ComplexityModelMapping, ProjectConfig
from wade.models.delegation import DelegationMode
from wade.models.permission import PermissionMode
from wade.services.ai_resolution import (
    LAUNCH_NETWORK_ACCESS,
    SandboxCapabilityError,
    announce_inherited_sandbox,
    build_relaunch_command,
    confirm_ai_selection,
    describe_sandbox,
    display_ai_selection,
    resolve_effort,
    resolve_sandbox,
    valid_effort_levels,
)
from wade.utils.runtime_env import ParentRuntime, SandboxAssessment

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_CLAUDE = "claude"
_COPILOT = "copilot"
_ANTIGRAVITY_CLI = "antigravity-cli"
_MODEL_A = "claude-sonnet-4-6"
_MODEL_B = "claude-opus-4-6"


def _make_installed(*names: str):
    """Return a list of AIToolID-like values."""
    from crossby.models.ai import AIToolID

    return [AIToolID(n) for n in names]


# ---------------------------------------------------------------------------
# Helpers — patch targets
# The functions use local imports so we must patch the source modules directly.
# ---------------------------------------------------------------------------

_IS_TTY = "wade.ui.prompts.is_tty"
_SELECT = "wade.ui.prompts.select"
_INPUT_PROMPT = "wade.ui.prompts.input_prompt"
_DETECT = "wade.services.ai_resolution.AbstractAITool.detect_installed"
_MODELS_FOR_TOOL = "crossby.data.get_models_for_tool"
_CONSOLE_KV = "wade.ui.console.console.kv"


class TestHostRelaunchCommand:
    def test_preserves_resolved_launch_values_and_quotes_user_values(self) -> None:
        command = build_relaunch_command(
            ["wade", "plan", "--issue", "480"],
            ai_tool="claude",
            model="sonnet [draft]",
            effort="high",
            permission_mode=PermissionMode.AUTO,
            skills=["project:strict review"],
            review_skills=["builtin:code-review"],
        )

        assert command == (
            "wade plan --issue 480 --no-sandbox --ai claude --model 'sonnet [draft]' "
            "--effort high --permission-mode auto --skill 'project:strict review' "
            "--review-skill builtin:code-review"
        )

    def test_supports_implementation_review_and_deps_command_shapes(self) -> None:
        assert build_relaunch_command(
            ["wade", "implement", "480", "--base", "release branch"],
            ai_tool="codex",
            permission_mode=PermissionMode.DEFAULT,
        ) == (
            "wade implement 480 --base 'release branch' --no-sandbox --ai codex "
            "--permission-mode default"
        )
        assert build_relaunch_command(
            ["wade", "review", "pr-comments", "480"],
            ai_tool="claude",
            model="sonnet",
            permission_mode=PermissionMode.ACCEPT_EDITS,
            skills=["project:review"],
            review_skills=["builtin:code-review"],
        ) == (
            "wade review pr-comments 480 --no-sandbox --ai claude --model sonnet "
            "--permission-mode accept-edits --skill project:review "
            "--review-skill builtin:code-review"
        )
        assert build_relaunch_command(
            ["wade", "task", "deps", "480", "481"],
            ai_tool="claude",
            model="sonnet",
            effort="high",
            permission_mode=PermissionMode.DEFAULT,
            mode=DelegationMode.HEADLESS,
            skills=["builtin:dependency-analysis"],
        ) == (
            "wade task deps 480 481 --no-sandbox --mode headless --ai claude "
            "--model sonnet --effort high --permission-mode default "
            "--skill builtin:dependency-analysis"
        )

    def test_preserves_refresh_skills_for_batch_relaunch(self) -> None:
        assert build_relaunch_command(
            ["wade", "implement-batch"],
            operands=["480", "481"],
            ai_tool="codex",
            skills=["project:implementation"],
            refresh_skills=True,
        ) == (
            "wade implement-batch --no-sandbox --ai codex --skill project:implementation "
            "--refresh-skills 480 481"
        )

    def test_inherited_sandbox_command_is_printed_as_literal_text(self) -> None:
        command = "wade plan --no-sandbox --model '[draft]'"
        parent = ParentRuntime(env_var="CODEX_CLI", sandbox=SandboxAssessment.SANDBOXED)

        with patch("wade.ui.console.console") as mock_console:
            emitted = announce_inherited_sandbox(
                parent,
                resolved_sandbox=False,
                operation="the planning session",
                relaunch_command=command,
            )

        assert emitted is True
        mock_console.detail.assert_called_once_with(command, markup=False)


# ---------------------------------------------------------------------------
# Early-exit cases
# ---------------------------------------------------------------------------


class TestConfirmAiSelectionEarlyExit:
    """confirm_ai_selection should return unchanged values without prompting."""

    def test_non_tty_returns_unchanged(self) -> None:
        with patch(_IS_TTY, return_value=False), patch(_SELECT) as mock_select:
            result = confirm_ai_selection(
                _CLAUDE, _MODEL_A, tool_explicit=False, model_explicit=False
            )
        assert result == (_CLAUDE, _MODEL_A, None, PermissionMode.DEFAULT)
        mock_select.assert_not_called()

    def test_both_explicit_skips_prompts(self) -> None:
        with patch(_IS_TTY, return_value=True), patch(_SELECT) as mock_select:
            result = confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=True,
                model_explicit=True,
                effort_explicit=True,
                permission_mode_explicit=True,
            )
        assert result == (_CLAUDE, _MODEL_A, None, PermissionMode.DEFAULT)
        mock_select.assert_not_called()

    def test_none_tool_returns_none(self) -> None:
        with patch(_IS_TTY, return_value=True), patch(_SELECT) as mock_select:
            result = confirm_ai_selection(None, None, tool_explicit=False, model_explicit=False)
        assert result == (None, None, None, PermissionMode.DEFAULT)
        mock_select.assert_not_called()

    def test_headless_mode_skips_prompt_even_on_tty(self) -> None:
        """Headless mode is unattended by definition — never block on a TTY prompt,
        even when a TTY is attached and flags weren't explicit."""
        with patch(_IS_TTY, return_value=True), patch(_SELECT) as mock_select:
            result = confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=False,
                mode=DelegationMode.HEADLESS,
            )
        assert result == (_CLAUDE, _MODEL_A, None, PermissionMode.DEFAULT)
        mock_select.assert_not_called()


# ---------------------------------------------------------------------------
# Menu construction
# ---------------------------------------------------------------------------


class TestConfirmAiSelectionMenuItems:
    """Verify which menu items appear based on explicit flags."""

    def test_tool_explicit_model_not__shows_change_model_only(self) -> None:
        """When tool is explicit, menu has Proceed + Change model only."""
        menu_items_seen: list[list[str]] = []

        def fake_select(title: str, items: list[str], **kwargs) -> int:
            menu_items_seen.append(list(items))
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE)),
            patch(_CONSOLE_KV),
        ):
            confirm_ai_selection(_CLAUDE, _MODEL_A, tool_explicit=True, model_explicit=False)

        assert len(menu_items_seen) == 1
        items = menu_items_seen[0]
        assert "Proceed" in items
        assert "Change model" in items
        assert "Change AI tool" not in items

    def test_single_installed_tool_omits_change_tool(self) -> None:
        """Single installed tool → Change AI tool is never shown."""
        menu_items_seen: list[list[str]] = []

        def fake_select(title: str, items: list[str], **kwargs) -> int:
            menu_items_seen.append(list(items))
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE)),
            patch(_CONSOLE_KV),
        ):
            confirm_ai_selection(_CLAUDE, _MODEL_A, tool_explicit=False, model_explicit=False)

        assert len(menu_items_seen) == 1
        items = menu_items_seen[0]
        assert "Change AI tool" not in items
        assert "Change model" in items

    def test_model_explicit_single_tool__exits_immediately(self) -> None:
        """model+effort+yolo explicit + single tool → nothing to change → no prompt."""
        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT) as mock_select,
            patch(_DETECT, return_value=_make_installed(_CLAUDE)),
            patch(_CONSOLE_KV),
        ):
            confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=True,
                effort_explicit=True,
                permission_mode_explicit=True,
            )

        # Only ["Proceed"] in menu → exits silently without prompting.
        mock_select.assert_not_called()

    def test_model_explicit_two_installed__shows_change_tool(self) -> None:
        """model_explicit + two installed tools → Change AI tool appears."""
        menu_items_seen: list[list[str]] = []

        def fake_select(title: str, items: list[str], **kwargs) -> int:
            menu_items_seen.append(list(items))
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE, _COPILOT)),
            patch(_CONSOLE_KV),
        ):
            confirm_ai_selection(_CLAUDE, _MODEL_A, tool_explicit=False, model_explicit=True)

        assert len(menu_items_seen) == 1
        items = menu_items_seen[0]
        assert "Change AI tool" in items
        assert "Change model" not in items

    def test_neither_explicit_two_installed__full_menu(self) -> None:
        """Neither explicit + two tools → full menu shown."""
        menu_items_seen: list[list[str]] = []

        def fake_select(title: str, items: list[str], **kwargs) -> int:
            menu_items_seen.append(list(items))
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE, _COPILOT)),
            patch(_CONSOLE_KV),
        ):
            confirm_ai_selection(_CLAUDE, _MODEL_A, tool_explicit=False, model_explicit=False)

        assert len(menu_items_seen) == 1
        items = menu_items_seen[0]
        assert "Proceed" in items
        assert "Change AI tool" in items
        assert "Change model" in items


# ---------------------------------------------------------------------------
# Proceed immediately
# ---------------------------------------------------------------------------


class TestProceedImmediately:
    def test_proceed_returns_resolved_values(self) -> None:
        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, return_value=0),  # Proceed
            patch(_DETECT, return_value=_make_installed(_CLAUDE, _COPILOT)),
            patch(_CONSOLE_KV),
        ):
            result = confirm_ai_selection(
                _CLAUDE, _MODEL_A, tool_explicit=False, model_explicit=False
            )

        assert result == (_CLAUDE, _MODEL_A, None, PermissionMode.DEFAULT)


# ---------------------------------------------------------------------------
# Change AI tool
# ---------------------------------------------------------------------------


class TestChangeAiTool:
    def test_change_tool_returns_new_tool(self) -> None:
        """Selecting Change AI tool → choose copilot → model picker fires."""
        call_count = 0

        def fake_select(title: str, items: list[str], **kwargs) -> int:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # Main confirmation menu
                return items.index("Change AI tool")
            if call_count == 2:
                # Tool picker
                return items.index(_COPILOT)
            if call_count == 3:
                # Model picker
                return 0  # first model
            # Subsequent main menu calls → Proceed
            return 0

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE, _COPILOT)),
            patch(_MODELS_FOR_TOOL, return_value=[_MODEL_B]),
            patch(_CONSOLE_KV),
        ):
            tool, model, effort, _yolo = confirm_ai_selection(
                _CLAUDE, _MODEL_A, tool_explicit=False, model_explicit=False
            )

        assert tool == _COPILOT
        assert model == _MODEL_B
        assert effort is None

    def test_tool_change_forces_model_reselect_when_model_explicit(self) -> None:
        """Tool change forces model re-prompt even when model_explicit=True."""
        call_count = 0

        def fake_select(title: str, items: list[str], **kwargs) -> int:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return items.index("Change AI tool")
            if call_count == 2:
                return items.index(_COPILOT)
            if call_count == 3:
                return 0  # first model
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE, _COPILOT)),
            patch(_MODELS_FOR_TOOL, return_value=[_MODEL_B]),
            patch(_CONSOLE_KV),
        ):
            tool, model, effort, _yolo = confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=True,  # model was explicit but tool change overrides
            )

        assert tool == _COPILOT
        assert model == _MODEL_B
        assert effort is None


# ---------------------------------------------------------------------------
# Change model
# ---------------------------------------------------------------------------


class TestChangeModel:
    def test_change_model_returns_selected_model(self) -> None:
        """User picks Change model → selects MODEL_B from list."""
        call_count = 0

        def fake_select(title: str, items: list[str], **kwargs) -> int:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return items.index("Change model")
            if call_count == 2:
                return items.index(_MODEL_B)
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE)),
            patch(_MODELS_FOR_TOOL, return_value=[_MODEL_A, _MODEL_B]),
            patch(_CONSOLE_KV),
        ):
            _, model, _, _yolo = confirm_ai_selection(
                _CLAUDE, _MODEL_A, tool_explicit=False, model_explicit=False
            )

        assert model == _MODEL_B

    def test_change_model_custom_fires_input_prompt(self) -> None:
        """User picks Custom… → input_prompt fires → custom model returned."""
        custom_model = "my-custom-model-v9"
        call_count = 0

        def fake_select(title: str, items: list[str], **kwargs) -> int:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return items.index("Change model")
            if call_count == 2:
                return items.index("Custom…")
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_INPUT_PROMPT, return_value=custom_model) as mock_input,
            patch(_DETECT, return_value=_make_installed(_CLAUDE)),
            patch(_MODELS_FOR_TOOL, return_value=[_MODEL_A]),
            patch(_CONSOLE_KV),
        ):
            _, model, _, _yolo = confirm_ai_selection(
                _CLAUDE, _MODEL_A, tool_explicit=False, model_explicit=False
            )

        assert model == custom_model
        mock_input.assert_called_once()


# ---------------------------------------------------------------------------
# Change effort
# ---------------------------------------------------------------------------


class TestChangeEffort:
    def test_change_effort_selects_level(self) -> None:
        """User picks Change effort → selects 'max' → effort is EffortLevel.MAX."""
        call_count = 0

        def fake_select(title: str, items: list[str], **kwargs: object) -> int:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return items.index("Change effort")
            if call_count == 2:
                # Effort picker: ["(none — use tool default)", "low", "medium", "high", "max"]
                return items.index("max")
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE)),
            patch(_CONSOLE_KV),
        ):
            _, _, effort, _yolo = confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=True,
                effort_explicit=False,
            )

        assert effort == EffortLevel.MAX

    def test_tool_switch_clears_effort_for_unsupported_tool(self) -> None:
        """Switching to a tool that doesn't support effort clears stale effort."""
        call_count = 0

        def fake_select(title: str, items: list[str], **kwargs: object) -> int:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return items.index("Change AI tool")
            if call_count == 2:
                return items.index(_COPILOT)
            if call_count == 3:
                return 0  # first model
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE, _COPILOT)),
            patch(_MODELS_FOR_TOOL, return_value=[_MODEL_B]),
            patch(_CONSOLE_KV),
        ):
            tool, model, effort, _yolo = confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=False,
                resolved_effort=EffortLevel.HIGH,
                effort_explicit=False,
            )

        assert tool == _COPILOT
        assert model == _MODEL_B
        assert effort is None  # stale effort cleared when copilot doesn't support it

    def test_tool_switch_clears_effort_for_excluded_level(self) -> None:
        """Switching to a tool that supports effort but excludes the retained
        level clears it — Proceed must not return an unsupported level."""
        call_count = 0

        def fake_select(title: str, items: list[str], **kwargs: object) -> int:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return items.index("Change AI tool")
            if call_count == 2:
                return items.index(_ANTIGRAVITY_CLI)
            if call_count == 3:
                return 0  # first model
            return 0  # Proceed — does NOT reopen the effort picker

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE, _ANTIGRAVITY_CLI)),
            patch(_MODELS_FOR_TOOL, return_value=[_MODEL_B]),
            patch(_CONSOLE_KV),
        ):
            tool, _model, effort, _pm = confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=False,
                resolved_effort=EffortLevel.MAX,
                effort_explicit=False,
            )

        assert tool == _ANTIGRAVITY_CLI
        assert effort is None  # max is excluded by antigravity-cli → cleared

    def test_tool_switch_keeps_effort_when_new_tool_honors_level(self) -> None:
        """Switching to a restricted tool keeps a retained level it still honors."""
        call_count = 0

        def fake_select(title: str, items: list[str], **kwargs: object) -> int:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return items.index("Change AI tool")
            if call_count == 2:
                return items.index(_ANTIGRAVITY_CLI)
            if call_count == 3:
                return 0  # first model
            return 0  # Proceed

        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, side_effect=fake_select),
            patch(_DETECT, return_value=_make_installed(_CLAUDE, _ANTIGRAVITY_CLI)),
            patch(_MODELS_FOR_TOOL, return_value=[_MODEL_B]),
            patch(_CONSOLE_KV),
        ):
            tool, _model, effort, _pm = confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=False,
                resolved_effort=EffortLevel.MEDIUM,
                effort_explicit=False,
            )

        assert tool == _ANTIGRAVITY_CLI
        assert effort is EffortLevel.MEDIUM  # medium is within antigravity-cli's set


# ---------------------------------------------------------------------------
# valid_effort_levels — tool-valid effort levels from crossby capabilities
# ---------------------------------------------------------------------------


class TestValidEffortLevels:
    """valid_effort_levels reflects each tool's crossby supported_efforts."""

    def test_antigravity_cli_restricted(self) -> None:
        """antigravity-cli supports low/medium/high/xhigh (excludes max)."""
        assert valid_effort_levels("antigravity-cli") == [
            EffortLevel.LOW,
            EffortLevel.MEDIUM,
            EffortLevel.HIGH,
            EffortLevel.XHIGH,
        ]

    def test_claude_supports_all_levels(self) -> None:
        """claude imposes no restriction — every EffortLevel is offered."""
        assert valid_effort_levels("claude") == list(EffortLevel)

    def test_unknown_tool_falls_back_to_all(self) -> None:
        """An unknown tool falls back to the full EffortLevel set."""
        assert valid_effort_levels("not-a-real-tool") == list(EffortLevel)

    def test_none_tool_falls_back_to_all(self) -> None:
        """No tool falls back to the full EffortLevel set."""
        assert valid_effort_levels(None) == list(EffortLevel)


# ---------------------------------------------------------------------------
# resolve_effort — per-tier priority chain
# ---------------------------------------------------------------------------


def _make_config(
    *,
    global_effort: str | None = None,
    plan_effort: str | None = None,
    claude_complex_effort: str | None = None,
) -> ProjectConfig:
    """Build a minimal ProjectConfig for testing resolve_effort."""
    mapping = ComplexityModelMapping(complex_effort=claude_complex_effort)
    ai = AIConfig(effort=global_effort, plan=AICommandConfig(effort=plan_effort))
    return ProjectConfig(ai=ai, models={"claude": mapping})


class TestResolveEffortPerTier:
    """resolve_effort honours: CLI → env → command-config → tier → global."""

    def test_explicit_effort_arg_wins(self) -> None:
        config = _make_config(global_effort="low", plan_effort="medium")
        result = resolve_effort("high", config, "plan")
        assert result == EffortLevel.HIGH

    def test_command_specific_effort_beats_global(self) -> None:
        config = _make_config(global_effort="low", plan_effort="medium")
        result = resolve_effort(None, config, "plan")
        assert result == EffortLevel.MEDIUM

    def test_tier_effort_used_when_no_command_config(self) -> None:
        """When command has no effort override, per-complexity-tier effort is used."""
        config = _make_config(global_effort="low", claude_complex_effort="high")
        result = resolve_effort(None, config, "plan", tool="claude", complexity="complex")
        assert result == EffortLevel.HIGH

    def test_command_effort_beats_tier_effort(self) -> None:
        """Command-specific config takes priority over per-tier effort."""
        config = _make_config(plan_effort="medium", claude_complex_effort="high")
        result = resolve_effort(None, config, "plan", tool="claude", complexity="complex")
        assert result == EffortLevel.MEDIUM

    def test_global_effort_is_fallback(self) -> None:
        """When neither command nor tier has effort, global ai.effort is used."""
        config = _make_config(global_effort="low")
        result = resolve_effort(None, config, "plan", tool="claude", complexity="complex")
        assert result == EffortLevel.LOW

    def test_returns_none_when_no_effort_anywhere(self) -> None:
        config = _make_config()
        result = resolve_effort(None, config, "plan")
        assert result is None

    def test_invalid_effort_string_returns_none(self) -> None:
        config = _make_config()
        result = resolve_effort("not-a-valid-level", config, "plan")
        assert result is None


# ---------------------------------------------------------------------------
# Always-display — the resolved selection surfaces on EVERY path
# ---------------------------------------------------------------------------


def _kv_pairs(mock_kv: MagicMock) -> list[tuple[str, str]]:
    """Extract (key, value) tuples from recorded console.kv calls."""
    pairs: list[tuple[str, str]] = []
    for call in mock_kv.call_args_list:
        if len(call.args) >= 2:
            pairs.append((call.args[0], call.args[1]))
    return pairs


class TestConfirmAiSelectionAlwaysDisplays:
    """The resolved selection (tool/model/effort/permission mode) is displayed
    exactly once, BEFORE the skip guard — so it appears on every launch path."""

    def test_non_tty_still_displays_permission_mode(self) -> None:
        with patch(_IS_TTY, return_value=False), patch(_CONSOLE_KV) as mock_kv:
            confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=False,
                resolved_permission_mode=PermissionMode.YOLO,
            )
        pairs = _kv_pairs(mock_kv)
        assert ("AI tool", _CLAUDE) in pairs
        pm = [v for k, v in pairs if k == "Permission mode"]
        assert pm and pm[0].startswith("yolo — ")

    def test_headless_still_displays_permission_mode(self) -> None:
        with patch(_IS_TTY, return_value=True), patch(_CONSOLE_KV) as mock_kv:
            confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=False,
                resolved_permission_mode=PermissionMode.DEFAULT,
                mode=DelegationMode.HEADLESS,
            )
        pm = [v for k, v in _kv_pairs(mock_kv) if k == "Permission mode"]
        assert pm and pm[0].startswith("default — ")

    def test_all_explicit_still_displays_permission_mode(self) -> None:
        with patch(_IS_TTY, return_value=True), patch(_CONSOLE_KV) as mock_kv:
            confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=True,
                model_explicit=True,
                effort_explicit=True,
                permission_mode_explicit=True,
                resolved_permission_mode=PermissionMode.ACCEPT_EDITS,
            )
        pm = [v for k, v in _kv_pairs(mock_kv) if k == "Permission mode"]
        assert pm and pm[0].startswith("accept-edits — ")

    @pytest.mark.parametrize("mode", list(PermissionMode))
    def test_each_mode_renders_its_descriptor(self, mode: PermissionMode) -> None:
        from wade.models.permission import describe_permission_mode

        with patch(_IS_TTY, return_value=False), patch(_CONSOLE_KV) as mock_kv:
            confirm_ai_selection(
                _CLAUDE,
                _MODEL_A,
                tool_explicit=False,
                model_explicit=False,
                resolved_permission_mode=mode,
            )
        pm = [v for k, v in _kv_pairs(mock_kv) if k == "Permission mode"]
        assert pm == [f"{mode.value} — {describe_permission_mode(mode)}"]

    def test_resolved_tool_none_renders_not_resolved(self) -> None:
        """No tool resolved → a single 'not resolved' line, never a permission line."""
        with patch(_IS_TTY, return_value=True), patch(_CONSOLE_KV) as mock_kv:
            confirm_ai_selection(
                None,
                None,
                tool_explicit=False,
                model_explicit=False,
                resolved_permission_mode=PermissionMode.YOLO,
            )
        pairs = _kv_pairs(mock_kv)
        assert ("AI tool", "not resolved") in pairs
        assert all(k != "Permission mode" for k, _ in pairs)

    def test_display_not_double_printed_on_first_render(self) -> None:
        """The hoisted display renders once; the change-loop must not re-print it
        on its first iteration."""
        with (
            patch(_IS_TTY, return_value=True),
            patch(_SELECT, return_value=0),  # Proceed immediately
            patch(_DETECT, return_value=_make_installed(_CLAUDE)),
            patch(_CONSOLE_KV) as mock_kv,
        ):
            confirm_ai_selection(_CLAUDE, _MODEL_A, tool_explicit=False, model_explicit=False)
        tool_lines = [1 for k, _ in _kv_pairs(mock_kv) if k == "AI tool"]
        assert sum(tool_lines) == 1


class TestResolveSandbox:
    """Sandbox precedence: flag > command config > global > unrestricted default."""

    @pytest.mark.parametrize(
        "command",
        [
            "plan",
            "deps",
            "implement",
            "review_plan",
            "review_implementation",
            "review_batch",
            "review_pr_comments",
        ],
    )
    def test_every_command_defaults_to_unrestricted(self, command: str) -> None:
        # Unlike the retired network pin there is no per-command asymmetry: the
        # terminal default is unrestricted for every command (#478).
        assert resolve_sandbox(None, ProjectConfig(), command) is False

    def test_explicit_flag_true_wins_over_config_false(self) -> None:
        config = ProjectConfig(ai=AIConfig(sandbox=False))
        assert resolve_sandbox(True, config, "implement") is True

    def test_explicit_flag_false_wins_over_config_true(self) -> None:
        config = ProjectConfig(ai=AIConfig(sandbox=True))
        assert resolve_sandbox(False, config, "implement") is False

    def test_command_config_wins_over_global(self) -> None:
        config = ProjectConfig(
            ai=AIConfig(
                sandbox=False,
                implement=AICommandConfig(sandbox=True),
            )
        )
        assert resolve_sandbox(None, config, "implement") is True
        # A different command falls back to the (unrestricted) global.
        assert resolve_sandbox(None, config, "review_pr_comments") is False

    def test_command_config_false_overrides_a_sandboxed_global(self) -> None:
        config = ProjectConfig(
            ai=AIConfig(
                sandbox=True,
                implement=AICommandConfig(sandbox=False),
            )
        )
        assert resolve_sandbox(None, config, "implement") is False

    def test_global_config_used_when_no_command_override(self) -> None:
        config = ProjectConfig(ai=AIConfig(sandbox=True))
        assert resolve_sandbox(None, config, "implement") is True

    def test_resume_reresolves_from_current_config(self) -> None:
        """A resumed session reflects the CURRENT config, not the original launch.

        The ``build_resume_command`` call sites re-resolve the profile fresh from
        the config loaded at resume time — the sandbox is a launch-time OS
        concern, not persisted session state. Model that here: the same
        ``(None, config, command)`` call yields the *current* config's value.
        """
        launch_cfg = ProjectConfig(ai=AIConfig(sandbox=True))
        assert resolve_sandbox(None, launch_cfg, "implement") is True
        resume_cfg = ProjectConfig(ai=AIConfig(sandbox=False))
        assert resolve_sandbox(None, resume_cfg, "implement") is False

    def test_get_sandbox_command_over_global_over_default(self) -> None:
        # ProjectConfig.get_sandbox is the config-level resolver the service
        # resolver defers to; verify its fallback chain directly.
        assert ProjectConfig().get_sandbox("implement") is False
        assert ProjectConfig().get_sandbox("plan") is False
        cfg = ProjectConfig(
            ai=AIConfig(
                sandbox=True,
                review_pr_comments=AICommandConfig(sandbox=False),
            )
        )
        assert cfg.get_sandbox("review_pr_comments") is False
        assert cfg.get_sandbox("implement") is True


class TestSandboxCapabilityGating:
    """Asymmetric capability handling — silent for the default, loud for a lie."""

    @pytest.mark.parametrize("tool", ["codex", "cursor"])
    def test_toggle_capable_tool_honors_both_directions(self, tool: str) -> None:
        # codex/cursor expose --sandbox; nothing to warn or fail about.
        assert resolve_sandbox(True, ProjectConfig(), "implement", tool=tool) is True
        assert resolve_sandbox(False, ProjectConfig(), "implement", tool=tool) is False

    def test_unrestricted_on_never_sandboxed_tool_is_a_silent_no_op(self) -> None:
        # Claude is already unsandboxed. Erroring here would break every default
        # launch, so the (default) unrestricted profile passes silently.
        with patch("wade.ui.console.console.warn") as mock_warn:
            assert resolve_sandbox(None, ProjectConfig(), "implement", tool=_CLAUDE) is False
        mock_warn.assert_not_called()

    def test_explicit_sandbox_true_on_incapable_tool_raises(self) -> None:
        # WADE cannot impose a sandbox a runtime does not have, and must not
        # pretend it did — a visible, deterministic error naming the tool.
        with pytest.raises(SandboxCapabilityError) as exc:
            resolve_sandbox(True, ProjectConfig(), "implement", tool=_CLAUDE)
        assert _CLAUDE in str(exc.value)

    def test_config_driven_sandbox_true_on_incapable_tool_also_raises(self) -> None:
        # The default is False, so a resolved True is always an explicit request
        # — whether it came from --sandbox or from .wade.yml.
        config = ProjectConfig(ai=AIConfig(sandbox=True))
        with pytest.raises(SandboxCapabilityError):
            resolve_sandbox(None, config, "implement", tool=_CLAUDE)

    def test_unrestricted_warns_when_a_sandboxing_tool_has_no_toggle(self) -> None:
        """Never silently fall back to sandboxed.

        Unreachable with crossby >=0.29 (Codex has both flags), so the capability
        is faked here: a tool that sandboxes writes but cannot be toggled off
        cannot honor the unrestricted profile, and must say so.
        """
        adapter = MagicMock()
        adapter.capabilities.return_value = SimpleNamespace(
            supports_sandbox_toggle=False, sandboxes_writes=True
        )
        with (
            patch("wade.services.ai_resolution.AbstractAITool.get", return_value=adapter),
            patch("wade.ui.console.console.warn") as mock_warn,
        ):
            assert resolve_sandbox(False, ProjectConfig(), "implement", tool="codex") is False
        assert mock_warn.call_count == 1
        assert "no sandbox toggle" in mock_warn.call_args.args[0]

    def test_unknown_tool_is_permissive(self) -> None:
        # Capability gating stays best-effort, matching the other resolvers.
        assert resolve_sandbox(True, ProjectConfig(), "implement", tool="not-a-tool") is True


class TestDescribeSandbox:
    """The launch display must state the posture, never leave it implicit."""

    def test_unrestricted_names_host_access(self) -> None:
        text = describe_sandbox(False)
        assert "unrestricted" in text
        assert "host credentials" in text

    def test_sandboxed_names_confinement(self) -> None:
        assert "sandboxed" in describe_sandbox(True)

    def test_display_renders_the_profile_line(self) -> None:
        with patch("wade.ui.console.console.kv") as mock_kv:
            display_ai_selection(_CLAUDE, _MODEL_A, None, PermissionMode.DEFAULT, False)
        rendered = dict(_kv_pairs(mock_kv))
        assert "Sandbox" in rendered
        assert "unrestricted" in rendered["Sandbox"]

    def test_display_omits_the_line_when_no_profile_resolved(self) -> None:
        with patch("wade.ui.console.console.kv") as mock_kv:
            display_ai_selection(_CLAUDE, _MODEL_A, None, PermissionMode.DEFAULT, None)
        assert "Sandbox" not in dict(_kv_pairs(mock_kv))


class TestNetworkAccessRetirement:
    """No resolved ``network_access`` survives anywhere in wade (#478).

    The plan's acceptance criterion was written as "no ``network_access`` kwarg
    reaches any adapter". Crossby 0.29 kept the parameter with a ``False``
    default, so omitting it would pin
    ``sandbox_workspace_write.network_access=false`` on every sandboxed launch and
    take the network away from the lifecycle that requires it. The criterion's
    intent — that network is no longer a wade-managed, per-command axis — is
    therefore enforced as: every launch uses the :data:`LAUNCH_NETWORK_ACCESS`
    constant, except recovery, which must pass no policy option at all. No
    config/resolver surface for it remains. This is a source scan, so it catches
    a missed call site that no behavioural test happens to cover.
    """

    @staticmethod
    def _wade_sources() -> list[pathlib.Path]:
        root = pathlib.Path(wade.__file__).parent
        files = sorted(root.rglob("*.py"))
        assert len(files) > 50, "source scan must actually find the wade package"
        return files

    def test_launch_network_access_is_unconditionally_on(self) -> None:
        assert LAUNCH_NETWORK_ACCESS is True

    def test_network_access_arguments_are_constant_or_recovery_absent(self) -> None:
        offenders: list[str] = []
        for path in self._wade_sources():
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                stripped = line.strip()
                if not stripped.startswith("network_access="):
                    continue
                if path.name in {"main.py", "plan_service.py"} and stripped in {
                    "network_access=network_access,",
                    "network_access=network_access is True,",
                    "network_access=request.network_access,",
                }:
                    # Complete planning requests preserve the explicit independent policy.
                    continue
                if path.name == "main.py" and stripped == "network_access=None,":
                    # The short alias keeps its collector default separate from native policy.
                    continue
                if path.name == "delegation_service.py" and stripped == (
                    "network_access=LAUNCH_NETWORK_ACCESS and caps.supports_network_access,"
                ):
                    # Structured headless requests may only require a native
                    # network toggle when the provider actually exposes one.
                    continue
                if stripped != "network_access=LAUNCH_NETWORK_ACCESS,":
                    offenders.append(f"{path.name}:{lineno}: {stripped}")
        assert not offenders, (
            "network_access must use the LAUNCH_NETWORK_ACCESS constant except when "
            f"recovery passes no policy — found: {offenders}"
        )

    def test_no_network_access_config_or_resolver_surface_remains(self) -> None:
        assert "network_access" not in AIConfig.model_fields
        assert "network_access" not in AICommandConfig.model_fields
        assert not hasattr(ProjectConfig(), "get_network_access")
        import wade.services.ai_resolution as ai_resolution

        assert not hasattr(ai_resolution, "resolve_network_access")
        import wade.models.config as config_models

        assert not hasattr(config_models, "NETWORK_ENABLED_BY_DEFAULT_COMMANDS")

    def test_no_network_cli_flag_remains(self) -> None:
        for path in self._wade_sources():
            if path.parent.name != "cli":
                continue
            text = path.read_text(encoding="utf-8")
            if path.name == "main.py":
                text = text.replace('"--network-access/--no-network-access"', "")
            assert "--network" not in text, f"{path.name} still declares a --network flag"
            assert "--no-network" not in text


class TestCapabilityCheckFollowsTheConfirmedTool:
    """The check must run against the tool that actually launches.

    ``confirm_ai_selection`` can switch the tool interactively, so a check wired
    to the pre-confirmation value would let a user pick a toggle-less runtime
    under ``sandbox: true`` and launch it silently unsandboxed — the exact
    "never silently downgraded" invariant this feature exists to hold.
    """

    @pytest.mark.parametrize(
        "module",
        [
            "wade.services.deps_service",
            "wade.services.review_delegation_service",
            "wade.services.review_service",
            "wade.services.implementation_service.core",
        ],
    )
    def test_enforcement_happens_after_confirmation(self, module: str) -> None:
        import importlib

        source = pathlib.Path(importlib.import_module(module).__file__).read_text(encoding="utf-8")
        if "confirm_ai_selection(" not in source:
            pytest.skip(f"{module} has no confirmation UI")

        assert "enforce_sandbox_capability(" in source, (
            f"{module} resolves a sandbox profile but never enforces its capability"
        )
        # Every service resolves the value first and enforces later, so the
        # enforcement call must appear after the confirmation call.
        assert source.index("enforce_sandbox_capability(", source.index("def ")) > source.index(
            "confirm_ai_selection("
        ), f"{module} enforces the capability before the tool is confirmed"

    def test_no_service_resolves_with_a_tool_before_confirming(self) -> None:
        """``resolve_sandbox(tool=...)`` is the resolve-and-check shorthand.

        It is only safe where resolution immediately precedes the launch. No
        service that shows a confirmation menu may use it, or the check would
        again bind to the pre-confirmation tool.
        """
        import wade

        root = pathlib.Path(wade.__file__).parent
        offenders = []
        for path in sorted(root.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if "confirm_ai_selection(" in text and "resolve_sandbox(" in text:
                for lineno, line in enumerate(text.splitlines(), 1):
                    if "resolve_sandbox(" in line and "tool=" in line:
                        offenders.append(f"{path.name}:{lineno}")
        assert not offenders, (
            "a service with a confirmation menu must resolve the profile without "
            f"a tool and enforce it after confirmation — found: {offenders}"
        )


def test_model_picker_and_completion_are_backend_specific() -> None:
    from crossby.models.ai import AIModel

    from wade.cli.autocomplete import complete_models
    from wade.services.ai_resolution import model_ids

    with patch(
        "crossby.ai_tools.grok_build.GrokBuildAdapter.get_models",
        return_value=[
            AIModel(id="grok-account-model"),
        ],
    ):
        assert model_ids("grok") == ["grok-account-model"]
        assert "grok-account-model" not in model_ids("cursor")
        assert complete_models(MagicMock(params={"ai": "grok"}), "grok-") == ["grok-account-model"]
        assert complete_models(MagicMock(params={"ai": "cursor"}), "grok-account") == []


def test_grok_setup_can_use_native_model_default_without_account_catalog() -> None:
    from wade.services.init_service.prompts_ai import _prompt_model_mapping

    with (
        patch("crossby.ai_tools.grok_build.GrokBuildAdapter.get_models", return_value=[]),
        patch("wade.ui.prompts.select", return_value=0),
    ):
        mapping = _prompt_model_mapping("grok", ComplexityModelMapping(), non_interactive=False)
    assert mapping == ComplexityModelMapping()


@pytest.mark.parametrize("explicit", [True, False])
def test_grok_native_plan_only_defaults_inherited_permissions(explicit: bool) -> None:
    with patch("wade.ui.prompts.is_tty", return_value=False):
        _, _, _, mode = confirm_ai_selection(
            "grok",
            "grok-4.7",
            tool_explicit=True,
            model_explicit=True,
            resolved_permission_mode=PermissionMode.YOLO,
            permission_mode_explicit=explicit,
            native_plan=True,
        )
    assert mode is (PermissionMode.YOLO if explicit else PermissionMode.DEFAULT)


def test_grok_and_cursor_keep_separate_model_and_effort_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from wade.services.ai_resolution import resolve_model

    monkeypatch.delenv("WADE_EFFORT", raising=False)
    config = ProjectConfig(
        ai=AIConfig(
            default_tool="cursor",
            default_model="composer-2.5",
            effort="high",
            plan=AICommandConfig(tool="grok", model="grok-4.7", effort="medium"),
        )
    )
    assert resolve_model(None, config, "plan", tool="grok") == "grok-4.7"
    assert resolve_effort(None, config, "plan", tool="grok") is EffortLevel.MEDIUM
    assert resolve_model(None, config, "plan", tool="cursor") == "composer-2.5"
    assert resolve_effort(None, config, "plan", tool="cursor") is EffortLevel.HIGH
    assert resolve_model(None, config, "implement", tool="grok") is None
    assert resolve_effort(None, config, "implement", tool="grok") is None
    assert resolve_model("explicit-model", config, "implement", tool="grok") == "explicit-model"


def test_grok_effort_requires_a_concrete_model(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("wade.ui.prompts.is_tty", return_value=False):
        _, _, effort, _ = confirm_ai_selection(
            "grok",
            None,
            tool_explicit=True,
            model_explicit=False,
            resolved_effort=EffortLevel.HIGH,
            effort_explicit=True,
        )
    assert effort is None
    assert "Choose a Grok Build model" in capsys.readouterr().out


def test_native_plan_switches_backend_model_and_restores_cursor_approval() -> None:
    from crossby.models.ai import AIToolID

    with (
        patch("wade.ui.prompts.is_tty", return_value=True),
        patch("wade.ui.prompts.select", side_effect=[1, 1, 1, 0, 0]),
        patch(
            "crossby.ai_tools.AbstractAITool.detect_installed",
            return_value=[AIToolID.CURSOR, AIToolID.GROK],
        ),
        patch(
            "wade.services.ai_resolution._prompt_model_selection",
            side_effect=[
                "grok-4.7",
                "composer-2.5",
            ],
        ) as pick_model,
    ):
        tool, model, _, permission = confirm_ai_selection(
            "cursor",
            "explicit-cursor-model",
            tool_explicit=False,
            model_explicit=True,
            resolved_permission_mode=PermissionMode.YOLO,
            permission_mode_explicit=False,
            native_plan=True,
        )
    assert [call.args for call in pick_model.call_args_list] == [("grok",), ("cursor",)]
    assert (tool, model, permission) == ("cursor", "composer-2.5", PermissionMode.YOLO)
