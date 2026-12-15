"""Integration tests for init, update, and deinit commands."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from wade.cli.main import app

runner = CliRunner()


class TestInit:
    def test_init_creates_expected_managed_files(
        self, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """init should create the config and managed artifacts with current defaults."""
        monkeypatch.chdir(tmp_git_repo)
        (tmp_git_repo / "scripts").mkdir()
        (tmp_git_repo / "scripts" / "check.sh").write_text("#!/bin/sh\necho ok\n")

        result = runner.invoke(app, ["init", "--yes", "--ai", "claude"])
        assert result.exit_code == 0

        config_path = tmp_git_repo / ".wade.yml"
        assert config_path.exists(), "init should create .wade.yml"
        config = yaml.safe_load(config_path.read_text())
        assert config["version"] == 3
        assert config["recipes"]["by_complexity"]["easy"] == "quick-fix"
        assert config["checks"]["code"] == []  # No documentation mentions this script.
        assert config["ai"]["default_tool"] == "claude"
        assert config["models"]["claude"]["medium"] == {
            "model": "claude-sonnet-5",
            "effort": None,
        }
        assert config["models"]["claude"]["medium"] != config["models"]["claude"]["easy"]
        assert "permissions" not in config

        assert (tmp_git_repo / ".wade" / ".wade-managed").is_file()
        # AGENTS.md pointer is now written per-session in worktrees, not during init
        assert not (tmp_git_repo / "AGENTS.md").is_file()
        assert not (tmp_git_repo / "CLAUDE.md").exists()

        # init no longer writes a committed gitignore block
        gitignore_path = tmp_git_repo / ".gitignore"
        if gitignore_path.is_file():
            gitignore = gitignore_path.read_text()
            assert "# wade:start" not in gitignore

        # .wade/ should be self-ignoring
        assert (tmp_git_repo / ".wade" / ".gitignore").is_file()


class TestDeinit:
    def test_deinit_removes_config(
        self, tmp_wade_project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """deinit should remove .wade.yml and managed files."""
        monkeypatch.chdir(tmp_wade_project)

        # Create some managed files
        skills_dir = tmp_wade_project / ".claude" / "skills"
        skills_dir.mkdir(parents=True, exist_ok=True)

        result = runner.invoke(
            app,
            ["deinit", "--force"],  # Non-TTY: confirm() returns default=False, so use --force
        )
        # Deinit should remove .wade.yml when forced
        assert result.exit_code == 0
        config_path = tmp_wade_project / ".wade.yml"
        assert not config_path.exists(), ".wade.yml should be removed after deinit"
