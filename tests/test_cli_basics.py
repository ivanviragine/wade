"""Basic CLI smoke tests — version, help, subcommand structure."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

import wade
from wade.cli.main import app

runner = CliRunner()


class TestVersion:
    def test_version_flag(self) -> None:
        result = runner.invoke(app, ["--version"])
        assert result.exit_code == 0
        assert "wade" in result.output
        assert wade.__version__ in result.output

    def test_version_short_flag(self) -> None:
        result = runner.invoke(app, ["-V"])
        assert result.exit_code == 0
        assert wade.__version__ in result.output


class TestHelp:
    @pytest.mark.parametrize("args", [[], ["--help"]])
    def test_help(self, args: list[str]) -> None:
        result = runner.invoke(app, args)
        assert result.exit_code == 0
        for command in (
            "today",
            "standup",
            "park",
            "plan",
            "implement",
            "resume",
            "feedback",
            "review",
            "merge",
            "ui",
        ):
            assert command in result.output
        assert "implementation-session" not in result.output

    @pytest.mark.parametrize(
        "command",
        [
            "plan",
            "implement",
            "resume",
            "feedback",
            "task",
            "project",
            "worktree",
            "skills",
            "knowledge",
        ],
    )
    def test_command_help(self, command: str) -> None:
        result = runner.invoke(app, [command, "--help"])
        assert result.exit_code == 0
        assert "Usage" in result.output


class TestCommandBehaviorWithoutContext:
    """Verify subcommand exit codes and output when run without git/gh context."""

    @pytest.fixture(autouse=True)
    def outside_checkout(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)

    def test_nonlive_commands_do_not_inherit_tracker_credentials(
        self, tmp_path_factory: pytest.TempPathFactory
    ) -> None:
        assert Path(os.environ["GH_CONFIG_DIR"]).is_relative_to(tmp_path_factory.getbasetemp())
        assert not set(os.environ).intersection(
            {
                "GH_TOKEN",
                "GITHUB_TOKEN",
                "GH_ENTERPRISE_TOKEN",
                "GITHUB_ENTERPRISE_TOKEN",
                "CLICKUP_API_TOKEN",
            }
        )

    @pytest.mark.parametrize("command", ["implement", "plan", "task read", "resume"])
    def test_rejects_missing_project(self, command: str) -> None:
        result = runner.invoke(app, [*command.split(), "42"])
        assert result.exit_code != 0
        assert result.output.strip() and "Traceback" not in result.output
        assert not Path(".wade").exists()


class TestTaskCommands:
    @pytest.fixture(autouse=True)
    def project(self, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from tests.integration.delivery_project import git

        monkeypatch.chdir(tmp_git_repo)
        (tmp_git_repo / ".wade.yml").write_text("version: 3\nprovider: {name: markdown}\n")
        git(tmp_git_repo, "add", ".wade.yml")
        git(tmp_git_repo, "commit", "-m", "Use a local tracker")
        monkeypatch.setattr("wade.services.approval.can_confirm", lambda: True)
        monkeypatch.setattr("wade.services.approval.prompts.confirm", lambda *a, **kw: True)

    @pytest.mark.parametrize(
        ("options", "body", "labels"),
        [
            ([], "", []),
            (["--body", "Details here"], "Details here", []),
            (["--body-file", "README.md"], "# Test Repo", []),
            (["--label", "bug", "--label", "urgent"], "", ["bug", "urgent"]),
        ],
    )
    def test_task_create(self, options: list[str], body: str, labels: list[str]) -> None:
        created = runner.invoke(app, ["task", "create", "--title", "My Bug", *options])
        assert created.exit_code == 0, created.output
        number = created.stdout.split()[1]
        read = runner.invoke(app, ["task", "read", number, "--json"])
        assert read.exit_code == 0, read.output
        task = json.loads(read.stdout)
        assert task["title"] == "My Bug"
        assert task["body"] == body
        assert task["labels"] == labels

    def test_task_create_body_file_not_found(self) -> None:
        result = runner.invoke(
            app, ["task", "create", "--title", "Fix", "--body-file", "absent.md"]
        )
        assert result.exit_code == 1
        assert "absent.md" in result.output
        assert not Path("ISSUES.md").exists()

    def test_task_list_exits(self) -> None:
        result = runner.invoke(app, ["task", "list"])
        assert result.exit_code == 0
        assert "No tasks found." in result.stdout
