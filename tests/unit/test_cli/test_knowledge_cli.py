"""Unit tests for knowledge CLI commands."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from wade.cli.main import app
from wade.models.config import KnowledgeConfig, ProviderID
from wade.services.knowledge_service import (
    KNOWLEDGE_TEMPLATE,
    resolve_ratings_path,
)
from wade.services.knowledge_settings import KnowledgeSettings

runner = CliRunner()


def _write_ratings(ratings_path: Path, counters: dict[str, dict[str, int]]) -> None:
    """Write a JSONL vote log that folds to the given per-entry counter dict.

    One seed record per entry — the append-only equivalent of the old counter YAML.
    """
    import json

    lines = [
        json.dumps(
            {
                "id": entry_id,
                "seed": True,
                "up": counts.get("up", 0),
                "down": counts.get("down", 0),
                "stale": counts.get("stale", 0),
                "superseded_by": counts.get("superseded_by"),
            },
            sort_keys=True,
        )
        for entry_id, counts in counters.items()
    ]
    ratings_path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


class TestKnowledgeGetCommand:
    def test_prints_content_when_file_exists(self, tmp_path: Path) -> None:
        content = "# Knowledge\n\n---\n\n## a1b2c3d4 | 2026-03-24 | plan\n\nSome content.\n\n---\n"
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get"])
        assert result.exit_code == 0
        assert "Some content." in result.output

    def test_exits_0_when_file_missing(self, tmp_path: Path) -> None:
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get"])
        assert result.exit_code == 0
        assert "No knowledge file found." in result.output

    def test_exits_1_when_disabled(self, tmp_path: Path) -> None:
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=False, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get"])
        assert result.exit_code == 1

    def test_exits_1_when_path_is_directory(self, tmp_path: Path) -> None:
        (tmp_path / "somedir").mkdir()
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="somedir"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get"])
        assert result.exit_code == 1
        assert "directory" in result.output.lower()

    def test_exits_1_on_os_error(self, tmp_path: Path) -> None:
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with (
            patch("wade.services.knowledge_settings.knowledge_settings", return_value=config),
            patch(
                "wade.services.knowledge_service.get_annotated_knowledge",
                side_effect=OSError("Permission denied"),
            ),
        ):
            result = runner.invoke(app, ["knowledge", "get"])
        assert result.exit_code == 1
        assert "Permission denied" in result.output

    def test_help_shows_get_command(self) -> None:
        result = runner.invoke(app, ["knowledge", "--help"])
        assert result.exit_code == 0
        assert "get" in result.output

    def test_min_score_filters_output(self, tmp_path: Path) -> None:
        content = (
            KNOWLEDGE_TEMPLATE
            + "\n## a1b2c3d4 | 2026-03-24 | plan\n\nGood.\n\n---\n"
            + "\n## f5e6d7c8 | 2026-03-20 | implementation\n\nBad.\n\n---\n"
        )
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        # Rate a1b2c3d4 up, f5e6d7c8 down
        ratings_path = resolve_ratings_path(tmp_path / "KNOWLEDGE.md")
        _write_ratings(
            ratings_path,
            {"a1b2c3d4": {"up": 2, "down": 0}, "f5e6d7c8": {"up": 0, "down": 2}},
        )
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get", "--min-score", "0"])
        assert result.exit_code == 0
        assert "Good." in result.output
        assert "Bad." not in result.output

    def test_annotates_headings_with_scores(self, tmp_path: Path) -> None:
        content = KNOWLEDGE_TEMPLATE + "\n## a1b2c3d4 | 2026-03-24 | plan\n\nContent.\n\n---\n"
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        ratings_path = resolve_ratings_path(tmp_path / "KNOWLEDGE.md")
        _write_ratings(ratings_path, {"a1b2c3d4": {"up": 3, "down": 1}})
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get"])
        assert result.exit_code == 0
        assert "[utility:+3/-1; unverified; unavailable]" in result.output

    def test_search_on_empty_file_prints_no_results(self, tmp_path: Path) -> None:
        # Create knowledge file with only template header
        (tmp_path / "KNOWLEDGE.md").write_text(KNOWLEDGE_TEMPLATE, encoding="utf-8")
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get", "--search", "foo"])
        assert result.exit_code == 0
        assert "No entries matched your search." in result.output

    def test_tag_filter_on_empty_file_prints_no_results(self, tmp_path: Path) -> None:
        # Create knowledge file with only template header
        (tmp_path / "KNOWLEDGE.md").write_text(KNOWLEDGE_TEMPLATE, encoding="utf-8")
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get", "--tag", "foo"])
        assert result.exit_code == 0
        assert "No entries matched your search." in result.output

    def test_search_with_no_matches_prints_no_results(self, tmp_path: Path) -> None:
        content = KNOWLEDGE_TEMPLATE + "\n## a1b2c3d4 | 2026-03-24 | plan\n\nDocker stuff.\n\n---\n"
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get", "--search", "nonexistent"])
        assert result.exit_code == 0
        assert "No entries matched your search." in result.output
        assert "Docker stuff." not in result.output

    def test_tag_filter_with_no_matches_prints_no_results(self, tmp_path: Path) -> None:
        content = (
            KNOWLEDGE_TEMPLATE
            + "\n## a1b2c3d4 | 2026-03-24 | plan | tags: git\n\nGit stuff.\n\n---\n"
        )
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get", "--tag", "docker"])
        assert result.exit_code == 0
        assert "No entries matched your search." in result.output
        assert "Git stuff." not in result.output

    def test_search_finds_plain_entries(self, tmp_path: Path) -> None:
        content = (
            KNOWLEDGE_TEMPLATE
            + "\n## Git Worktree Tips\n\nAlways isolate work in worktrees.\n\n---\n\n"
            + "## Docker Tips\n\nUnrelated.\n\n---\n"
        )
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get", "--search", "worktree", "--no-filter"])
        assert result.exit_code == 0
        assert "Worktree" in result.output
        assert "Unrelated." not in result.output

    def test_plain_entry_not_score_annotated(self, tmp_path: Path) -> None:
        content = KNOWLEDGE_TEMPLATE + "\n## My Plain Entry\n\nPlain content.\n\n---\n"
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get"])
        assert result.exit_code == 0
        assert "Plain content." in result.output
        assert "[+" not in result.output

    def test_stale_feedback_never_hides_entry_by_default(self, tmp_path: Path) -> None:
        content = (
            KNOWLEDGE_TEMPLATE
            + "\n## a1b2c3d4 | 2026-03-24 | plan\n\nStale content.\n\n---\n"
            + "\n## f5e6d7c8 | 2026-03-20 | implementation\n\nFresh content.\n\n---\n"
        )
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        ratings_path = resolve_ratings_path(tmp_path / "KNOWLEDGE.md")
        _write_ratings(ratings_path, {"a1b2c3d4": {"up": 0, "down": 0, "stale": 2}})
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get"])
        assert result.exit_code == 0
        assert "Stale content." in result.output
        assert "Fresh content." in result.output

    def test_no_filter_bypasses_stale_filter(self, tmp_path: Path) -> None:
        content = (
            KNOWLEDGE_TEMPLATE + "\n## a1b2c3d4 | 2026-03-24 | plan\n\nStale content.\n\n---\n"
        )
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        ratings_path = resolve_ratings_path(tmp_path / "KNOWLEDGE.md")
        _write_ratings(ratings_path, {"a1b2c3d4": {"up": 0, "down": 0, "stale": 5}})
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get", "--no-filter"])
        assert result.exit_code == 0
        assert "Stale content." in result.output

    def test_stale_annotation_shown_in_heading(self, tmp_path: Path) -> None:
        content = KNOWLEDGE_TEMPLATE + "\n## a1b2c3d4 | 2026-03-24 | plan\n\nContent.\n\n---\n"
        (tmp_path / "KNOWLEDGE.md").write_text(content, encoding="utf-8")
        ratings_path = resolve_ratings_path(tmp_path / "KNOWLEDGE.md")
        _write_ratings(ratings_path, {"a1b2c3d4": {"up": 2, "down": 0, "stale": 1}})
        config = KnowledgeSettings(
            provider=ProviderID.GITHUB,
            main_ref=None,
            project_root=str(tmp_path),
            knowledge=KnowledgeConfig(enabled=True, path="KNOWLEDGE.md"),
        )
        with patch("wade.services.knowledge_settings.knowledge_settings", return_value=config):
            result = runner.invoke(app, ["knowledge", "get", "--no-filter"])
        assert result.exit_code == 0
        assert "[utility:+2/-0/stale:1; unverified; unavailable]" in result.output
