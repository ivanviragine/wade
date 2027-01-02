"""Public Crossby contracts used by the personal workflow, planner and review runner."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

import pytest
from crossby import api, prerequisites
from crossby.ai_tools import AbstractAITool, preflight_plan_session
from crossby.config.skills import SKILLS_DIR
from crossby.models.ai import AIToolID, PlanSessionRequest, PlanSessionResult
from pydantic import ValidationError

from wade.models.recipe import Participant
from wade.models.run import Assessment
from wade.services.delivery import runtime


def test_crossby_version_and_skill_root_mapping_contract() -> None:
    assert version("crossby").startswith("0.100.")
    assert callable(prerequisites.inspect_setup)
    assert callable(prerequisites.format_setup)
    assert api.EffortLevel.XHIGH in api.model_efforts(AIToolID.ANTIGRAVITY_CLI, "gemini-helium")
    assert SKILLS_DIR == {
        AIToolID.CLAUDE: ".claude/skills",
        AIToolID.CURSOR: ".cursor/skills",
        AIToolID.GROK: ".grok/skills",
        AIToolID.CODEX: ".agents/skills",
        AIToolID.ANTIGRAVITY_CLI: ".agents/skills",
        AIToolID.COPILOT: ".github/skills",
    }
    assert set(AIToolID) - set(SKILLS_DIR) == {
        AIToolID.ANTIGRAVITY,
        AIToolID.VSCODE,
        AIToolID.OPENCODE,
    }


def test_public_terminal_contract() -> None:
    assert callable(api.pty_supported)
    assert callable(api.open_terminal)
    assert callable(api.terminal_url)
    assert callable(api.record_codex_start)
    assert api.InteractiveUsage().usage is None


def test_complete_session_contract_is_distinct_from_legacy_launch(tmp_path: Path) -> None:
    assert callable(preflight_plan_session)
    assert callable(AbstractAITool.run_plan_session)
    assert set(PlanSessionRequest.model_fields) == {
        "prompt",
        "working_dir",
        "model",
        "effort",
        "trusted_dirs",
        "plan_output_dir",
        "sandbox",
        "network_access",
        "approval_policy",
        "command_policy",
        "transport",
        "timeout_seconds",
    }
    assert set(PlanSessionResult.model_fields) == {
        "tool",
        "version",
        "plan",
        "session_id",
        "native_mode",
        "artifact_source",
        "binding",
        "exit_code",
        "thread_id",
        "turn_id",
        "artifact_id",
        "artifact_path",
        "usage",
    }
    with pytest.raises(ValidationError):
        PlanSessionRequest.model_validate({"prompt": "plan", "working_dir": tmp_path, "yolo": True})
    assert not AbstractAITool.get("copilot").capabilities().supports_plan_session


def test_review_requests_require_structured_output_and_read_only_access(tmp_path: Path) -> None:
    request = runtime.request(Participant(tool=AIToolID.CLAUDE), tmp_path, "Review")
    assert request.usage_details is True
    assert request.response_schema == Assessment.model_json_schema()
    assert request.require_blocked == {
        api.RestrictionChannel.FILE_EDITS,
        api.RestrictionChannel.SHELL_WRITES,
    }
    for entry in (api.under_agent, api.preflight, api.ask, api.record_usage_attempt):
        assert callable(entry)


def test_interactive_plan_startup_events_contract() -> None:
    from crossby.ai_tools import InteractiveLaunchEvent, InteractiveLaunchEventKind
    from crossby.models.ai import PlanModeActivation

    caps = AbstractAITool.get("codex").capabilities()
    assert caps.supports_plan_mode
    assert caps.plan_mode.activation is PlanModeActivation.TERMINAL_INPUT
    assert caps.plan_mode.supports_ready_event
    assert caps.plan_mode.collector_verified_version == "0.153.4"
    assert set(InteractiveLaunchEvent.model_fields) == {"kind", "tool_id"}
    assert {kind.value for kind in InteractiveLaunchEventKind} == {
        "plan_ready",
        "message_submitted",
    }
