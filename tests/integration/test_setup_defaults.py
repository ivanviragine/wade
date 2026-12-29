"""A fresh primary checkout, scoped settings and the shipped first-run skill."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
import yaml
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID

from tests.integration import test_daily, test_delivery_preview
from tests.integration.test_cockpit_actions import browser, refresh
from tests.integration.test_daily import cli, git
from wade.config.loader import ConfigError
from wade.git.repo import GitError
from wade.models.ask_chat import SetupReply
from wade.models.config import ProviderID
from wade.models.defaults import Defaults
from wade.models.preferences import Edit
from wade.models.task import Complexity
from wade.providers import github
from wade.services import approval, ask, daily_sources, preferences, project_setup, user_defaults
from wade.services.cockpit_server import CockpitServer

project = test_daily.project
target = test_delivery_preview.project


def test_defaults_only_seed_new_drafts_and_private_overrides_never_edit_policy(
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    values = {
        "assistant": {"tool": "claude", "model": "claude-opus-5.6", "effort": "high"},
        "recipes": {"easy": "feature"},
        "reviewers": ["acme/team"],
        "timeouts": {"github": 24},
    }
    assert "config.yml" in cli("config", "defaults", "--set", json.dumps(values))
    assert json.loads(cli("config", "defaults", "--json")) == values
    assert ask.preference() == user_defaults.read().effective
    first = preferences.inspect(target)
    assert "models" not in first.settings and "ai" not in first.settings
    rules = yaml.safe_load(project_setup.propose(target).content)
    assert rules["recipes"]["by_complexity"]["easy"] == "feature"
    assert rules["recipes"]["defaults"]["pr_review"]["reviewers"] == ["acme/team"]
    draft = preferences.draft(target, Edit(revision=first.revision, patch={}))
    assert draft.models[AIToolID.CLAUDE][Complexity.EASY].effort == "high"
    assert daily_sources.refresh_seconds(ProviderID.GITHUB, target) == 24
    test_delivery_preview.publish_config(
        target,
        test_delivery_preview.RULES + "project: {required_reviews: [implementation_review]}\n",
    )
    repository = project_setup.resolve_target(target)
    assert repository.config.ai.default_tool == "codex"
    assert not repository.config.recipes.by_complexity
    assert repository.config.recipes.defaults.pr_review is None
    previous = (target / ".wade.yml").read_bytes()
    private = {"assistant": {"tool": "claude"}, "timeouts": {"github": 19, "clickup": 16}}
    assert "info/exclude" in cli(
        "config", "defaults", "--scope", "local", "--set", json.dumps(private)
    )
    assert json.loads(cli("config", "defaults", "--scope", "local", "--json")) == private
    assert git("check-ignore", ".wade.local.yml") == ".wade.local.yml"
    assert (target / ".wade.yml").read_bytes() == previous
    assert daily_sources.refresh_seconds(ProviderID.GITHUB, target) == 19
    monkeypatch.setenv("WADE_GITHUB_TIMEOUT_SECONDS", "41")
    assert daily_sources.refresh_seconds(ProviderID.GITHUB, target) == 41
    assert daily_sources.refresh_seconds(ProviderID.CLICKUP, target) == 16
    result = project_setup.resolve_target(target)
    assert result.config.ai.default_tool == "claude"
    assert result.config.project.required_reviews == ("implementation_review",)
    assert result.config.checks == repository.config.checks
    assert result.config_digest == repository.config_digest
    assert "trunk" in cli("implement", "42", "--preview")


def test_decline_changed_revision_and_unsafe_overrides(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    layers = user_defaults.read(project)
    local = project / ".wade.local.yml"
    values = Defaults.model_validate({"timeouts": {"clickup": 15}})
    monkeypatch.setattr(approval, "confirm_action", lambda *_: False)
    assert not user_defaults.save(project, "local", values, layers.revision, lambda _: None)
    assert not local.exists()
    assert ".wade.local.yml" not in (project / ".git/info/exclude").read_text()

    def change(*_: object) -> bool:
        folder = Path.home() / ".wade"
        folder.mkdir(exist_ok=True)
        (folder / "config.yml").write_text("timeouts: {github: 21}\n")
        return True

    monkeypatch.setattr(approval, "confirm_action", change)
    with pytest.raises(ConfigError, match="changed"):
        user_defaults.save(project, "local", values, layers.revision, lambda _: None)
    assert not local.exists()
    local.symlink_to(Path.home() / ".wade/config.yml")
    with pytest.raises(ConfigError, match="regular"):
        user_defaults.read(project)
    local.unlink()
    local.write_text("timeouts: {clickup: 20}\n")
    with pytest.raises(ConfigError, match="ignored"):
        user_defaults.read(project)
    git("add", "-f", local.name)
    with pytest.raises(GitError, match="tracked"):
        user_defaults.read(project)


@pytest.mark.parametrize(
    "data",
    [
        {"project": {"required_reviews": []}},
        {"checks": {"code": ["true"]}},
        {"provider": {"name": "github"}},
        {"timeouts": {"github": 121}},
        {"timeouts": {"clickup": 0}},
        {"reviewers": ["user"]},
        {"assistant": {"tool": "claude", "token": "pk_private_1234"}},
    ],
)
def test_private_file_is_an_allowlist(project: Path, data: dict[str, Any]) -> None:
    output = cli("config", "defaults", "--scope", "local", "--set", json.dumps(data), ok=False)
    assert "pk_private_1234" not in output
    assert not (project / ".wade.local.yml").exists()


def test_setup_turn_bound_to_opened_checkout_and_missing_revision(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    answer = Mock(
        return_value=SetupReply(
            answer="Choose a tracker.", tracker="github", step=None, complexity=None, recipe=None
        )
    )
    monkeypatch.setattr("wade.services.ask_chat.consult", answer)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        refresh(tab)
        hint = tab.post("/api/settings", json={"action": "setup_hint"}).raise_for_status().json()
        turn = dict(
            action="setup",
            id="a" * 32,
            choice={"tool": "codex"},
            project=".",
            revision=hint["revision"],
            step="tracker",
            tracker="github",
            checks=False,
            statuses=False,
            connected_list=False,
            board=False,
            question="Start",
        )
        for change in (
            {"project": "different"},
            {"token": "pk_hidden_123456"},
            {"question": "pk_hidden_123456"},
            {"history": [{"question": "ghp_hidden1234", "answer": "Hello"}]},
        ):
            response = tab.post("/api/chat", json=turn | change)
            assert response.status_code == 400 and "hidden" not in response.text
        assert not answer.called
        assert tab.post("/api/chat", json=turn).raise_for_status().json()["tracker"] == "github"
        assert not (project / ".wade.yml").exists()

        def changed(*args: Any) -> SetupReply:
            (project / ".wade.yml").write_text("version: 3\n")
            return answer.return_value

        answer.side_effect = changed
        assert tab.post("/api/chat", json=turn).status_code == 400
        assert tab.post("/api/chat", json=turn).status_code == 400
        assert answer.call_count == 2


def test_missing_file_does_not_restart_setup_for_an_existing_project(target: Path) -> None:
    assert preferences.missing_revision(target)
    test_delivery_preview.publish_config(target, test_delivery_preview.RULES)
    git("rm", ".wade.yml")
    assert preferences.missing_revision(target) is None
    git("remote", "set-head", "origin", "trunk")
    git("commit", "-m", "Remove only on the working branch")
    assert preferences.missing_revision(target) is None


def test_changing_inherited_defaults_cancels_approval(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = project / ".wade.yml"
    layers = Path.home() / ".wade"
    layers.mkdir(exist_ok=True)
    path = layers / "config.yml"
    path.write_text("assistant: {tool: codex}\n")
    proposal = preferences.propose(project, Edit(patch={}))

    def answer(*_: object) -> bool:
        path.write_text("assistant: {tool: claude}\n")
        return True

    monkeypatch.setattr(project_setup, "confirm_action", answer)
    with pytest.raises(ConfigError, match="defaults changed"):
        preferences.apply(project, proposal.id, lambda _: None)
    assert not shared.exists()
    with pytest.raises(ConfigError):
        preferences.apply(project, proposal.id, lambda _: None)


def test_read_only_github_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    call = Mock()
    monkeypatch.setattr(github, "run", call)
    for repository in (
        "other.example/acme/demo",
        "notgithub.com/acme/demo",
        "github.com/acme/demo/other",
        "github.com/../demo",
        "github.com/acme/demo?fields=data",
    ):
        assert github.inspect_access(repository).state == "origin"
    assert not call.called
    call.return_value = subprocess.CompletedProcess([], 4, "", "401 secret")
    result = github.inspect_access("github.com/acme/demo")
    assert result.state == "auth" and "secret" not in result.message
    call.side_effect = [
        subprocess.CompletedProcess([], 0, "jan\n", ""),
        subprocess.CompletedProcess([], 0, "Acme/Demo\ntrue\n", ""),
    ]
    result = github.inspect_access("github.com/acme/demo")
    assert result.state == "ready" and "jan" in result.message
    assert 0 < call.call_args.kwargs["timeout"] <= 10
    assert all(
        item.args[0][:4] == ["gh", "api", "--hostname", "github.com"]
        for item in call.call_args_list
    )
    call.side_effect = subprocess.TimeoutExpired("gh", 10)
    assert github.inspect_access("github.com/acme/demo").state == "timeout"
