"""Project configuration previews share the init contract, not a YAML write shortcut."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
import yaml
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from typer.testing import CliRunner

from wade.cli.main import app
from wade.git.checkout import checkout_locations
from wade.services import approval, project_setup
from wade.utils.http import APIError, HTTPClient

runner = CliRunner()


def cli(*args: str, code: int = 0, stdin: str | None = None) -> str:
    result = runner.invoke(app, ["config", *args], input=stdin)
    assert result.exit_code == code, (result.output, result.exception)
    return result.output


def propose(patch: str) -> str:
    return str(json.loads(cli("propose", patch, "--json"))["id"])


@pytest.fixture
def root(tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_git_repo.resolve()
    monkeypatch.chdir(root)
    monkeypatch.setenv("HOME", str(root.parent))
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    return root


def test_fresh_settings_select_tool_and_apply_once(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "ISSUES.md").write_text("# Issues")
    initial = json.loads(cli("show", "--json"))
    assert not initial["existing"] and initial["settings"]["provider"]["name"] == "markdown"
    assert any(t["tool"] == "codex" and t["installed"] for t in initial["tools"])
    patch = {
        "ai": {"default_tool": "claude"},
        "project": {"base_branch": "integration"},
        "checks": {"code": ["npm test"]},
    }
    draft = json.loads(
        cli("propose", "-", "--revision", initial["revision"], "--json", stdin=json.dumps(patch))
    )
    assert "+  default_tool: claude" in draft["diff"]
    path = root / ".wade.yml"
    assert not path.exists()
    assert "separate terminal" in cli("apply", draft["id"], code=1, stdin="y\n")
    assert not path.exists()
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(side_effect=[False, True]))
    assert "Cancelled" in cli("apply", draft["id"], stdin="n\n", code=1)
    assert not path.exists()
    assert "Saved" in cli("apply", draft["id"], stdin="y\n")
    settings = project_setup.check_local(root)
    assert settings.project.base_branch == "integration"
    assert settings.models[AIToolID.CLAUDE] == project_setup.model_defaults(AIToolID.CLAUDE)
    _, common = checkout_locations(root)
    assert project_setup.preferred_settings(root, common) == settings
    assert "changed" in cli("apply", draft["id"], code=1)
    assert "changed" in cli("propose", "{}", "--revision", initial["revision"], code=1)


def test_preserve_unrelated_settings_and_comments(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = root / ".wade.yml"
    path.write_text("""# owned by the project
version: 3
project:
  base_branch: shared  # preserve me
  setup: [npm ci]
provider:
  name: clickup
  settings: {team_id: '123', list_id: "001"}
ai:
  default_tool: codex
""")
    key = propose('{"provider":{"status_aliases":{"in_review":["QA","Review"]}},"ai":null}')
    monkeypatch.setattr(project_setup, "confirm_action", lambda *args: True)
    cli("apply", key)
    data = yaml.safe_load(path.read_bytes())
    assert data["provider"]["settings"] == {"team_id": "123", "list_id": "001"}
    assert data["provider"]["status_aliases"]["in_review"][0] == "QA"
    assert "ai" not in data
    assert data["project"] == {"base_branch": "shared", "setup": ["npm ci"]}
    assert "# owned by the project" in path.read_text() and "# preserve me" in path.read_text()
    assert "No settings changed" in cli("propose", "{}", code=1)
    assert "Invalid" in cli("propose", '{"provider":{"api_token":"private"}}', code=1)


def test_stale_proposals_and_edits_during_confirmation(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = root / ".wade.yml"
    file.write_text("version: 3\n")
    key = propose('{"ai":{"default_tool":"codex"}}')
    other = propose('{"ai":{"default_tool":"claude"}}')
    assert "changed" in cli("apply", key, code=1)

    def change(*args: object) -> bool:
        file.write_text("version: 3 # changed\n")
        return True

    monkeypatch.setattr(project_setup, "confirm_action", change)
    assert "changed" in cli("apply", other, code=1)
    assert file.read_text() == "version: 3 # changed\n"
    assert "valid JSON" in cli("propose", "bad input", code=1)
    file.write_text("version: 2\n")
    assert "requires version: 3" in cli("show", code=1)


def test_discover_clickup_without_fetching_tasks_or_logging_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLICKUP_API_TOKEN", "do-not-display")
    calls = []

    def get(path: str, **kwargs: Any) -> dict[str, Any]:
        calls.append(path)
        return {
            "/api/v2/team": {"teams": [{"id": 42, "name": "Acme", "members": ["private"]}]},
            "/api/v2/team/42/space": {"spaces": [{"id": "007", "name": "Product"}]},
            "/api/v2/space/007/list": {"lists": [{"id": "14", "name": "Tasks"}]},
            "/api/v2/space/007/folder": {
                "folders": [
                    {"id": "2", "name": "Backend", "lists": [{"id": "15", "name": "Tasks"}]},
                    {"id": "3", "name": "Empty"},
                ]
            },
            "/api/v2/folder/3/list": {"lists": []},
            "/api/v2/list/15": {
                "id": "15",
                "statuses": [{"status": "Awaiting QA", "type": "custom"}],
            },
        }[path]

    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=get))
    raw = cli("clickup", "--json")
    assert json.loads(raw) == {"kind": "workspaces", "items": [{"id": "42", "name": "Acme"}]}
    assert "007" in cli("clickup", "--workspace", "42")
    assert "15 · Backend · Tasks" in cli("clickup", "--space", "007")
    assert "Awaiting QA · custom" in cli("clickup", "--list", "15")
    assert len(calls) == 6
    assert "just one" in cli("clickup", "--list", "15", "--space", "4", code=1)
    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=APIError(403, "do-not-display")))
    err = cli("clickup", code=1)
    assert "Cannot read ClickUp" in err and "do-not-display" not in err
    monkeypatch.delenv("CLICKUP_API_TOKEN")
    assert "CLICKUP_API_TOKEN" in cli("clickup", code=1)


def test_stable_sequences_unicode_and_aliases(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = root / ".wade.yml"
    path.write_bytes(b"version: 3\r\nchecks:\r\n  code:\r\n    - npm test\r\n")
    path.chmod(0o640)
    monkeypatch.setattr(project_setup, "confirm_action", lambda *args: True)
    key = propose(
        '{"provider":{"name":"clickup","settings":{"team_id":"1","list_id":"2"},'
        '"status_aliases":{"in_review":["🔎 Review"]}}}'
    )
    result = cli("apply", key)
    assert "+++ .wade.yml" in result and "🔎 Review" in result
    assert (path.stat().st_mode & 0o777) == 0o640
    assert b"  code:\r\n    - npm test\r\n" in path.read_bytes()
    assert project_setup.check_local(root).provider.status_aliases["in_review"] == ("🔎 Review",)
    path.write_text(
        "version: 3\nmodels:\n  codex:\n    easy: &same {model: one}\n    medium: *same\n"
    )
    error = cli("propose", '{"models":{"codex":{"medium":{"model":"two"}}}}', code=1)
    assert "other settings" in error
    assert "two" not in path.read_text()


def test_failed_receipt_keeps_existing_settings(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = root / ".wade.yml"
    original = "version: 3\n"
    path.write_text(original)
    key = propose('{"checks":{"code":["npm test"]}}')
    monkeypatch.setattr(project_setup, "confirm_action", lambda *args: True)
    monkeypatch.setattr(project_setup, "_save_approval", Mock(side_effect=OSError))
    assert "restored" in cli("apply", key, code=1)
    assert path.read_text() == original


def test_discovery_uses_only_approved_credentials(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OTHER_CLICKUP", "fixture")
    monkeypatch.delenv("CLICKUP_API_TOKEN", raising=False)
    read = Mock(return_value={"teams": []})
    monkeypatch.setattr(HTTPClient, "get", read)
    project = root / ".wade.yml"
    project.write_text(
        "version: 3\nprovider:\n  name: clickup\n"
        "  settings: {team_id: '1', list_id: '2'}\n  api_token_env: OTHER_CLICKUP\n"
    )
    assert "CLICKUP_API_TOKEN" in cli("clickup", code=1)
    read.assert_not_called()
    monkeypatch.setattr(project_setup, "confirm_action", lambda *args: True)
    project_setup.save_setup(project_setup.propose(root), draft_only=False)
    assert "workspaces" in cli("clickup")
    read.assert_called_once()
    value = "pk_123_example"
    error = cli("propose", json.dumps({"provider": {"api_token_env": value}}), code=1)
    assert value not in error
    project.write_text(project.read_text() + "# new file\n")
    assert "CLICKUP_API_TOKEN" in cli("clickup", code=1)
    read.assert_called_once()


def test_status_mapping_rejects_overlapping_stages_before_choosing_rules(root: Path) -> None:
    provider = {
        "name": "clickup",
        "settings": {"team_id": "123", "list_id": "007"},
        "status_aliases": {"in_progress": ["Building"], "blocked": ["Waiting", "BUILDING"]},
    }
    result = cli("propose", json.dumps({"provider": provider}), code=1)
    assert "Ambiguous status" in result and "in_progress" in result and "blocked" in result
    assert not (root / ".wade.yml").exists()
    provider["status_aliases"] = {"in_progress": ["Building", "building"], "blocked": ["Waiting"]}
    assert propose(json.dumps({"provider": provider}))
