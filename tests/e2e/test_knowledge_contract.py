"""Knowledge reads stay scriptable. A checkout without a parked writer cannot author notes."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e._support import _run

pytestmark = [pytest.mark.e2e_docker, pytest.mark.contract]


def _write_knowledge_config(
    repo: Path, *, enabled: bool = True, path: str = "docs/KNOWLEDGE.md"
) -> None:
    config_path = repo / ".wade.yml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + "\nknowledge:\n"
        + f"  enabled: {'true' if enabled else 'false'}\n"
        + f"  path: {path}\n",
        encoding="utf-8",
    )


class TestKnowledgeCommands:
    def test_add_requires_a_parked_owner(self, e2e_repo: Path) -> None:
        _write_knowledge_config(e2e_repo)
        result = _run(
            ["knowledge", "add", "--session", "plan", "--text", "An observation"], e2e_repo
        )
        assert result.returncode == 1 and "Park the owning delivery" in result.stderr
        assert not (e2e_repo / "docs/KNOWLEDGE.md").exists()

    def test_knowledge_get_prints_contents_exactly_to_stdout(self, e2e_repo: Path) -> None:
        """knowledge get should print the file contents without extra formatting."""
        _write_knowledge_config(e2e_repo)
        knowledge_path = e2e_repo / "docs" / "KNOWLEDGE.md"
        knowledge_path.parent.mkdir(parents=True, exist_ok=True)
        expected = "# Project Knowledge\n\nPrefer labels.\n"
        knowledge_path.write_text(expected, encoding="utf-8")

        result = _run(["knowledge", "get"], cwd=e2e_repo)

        assert result.returncode == 0
        assert result.stdout == expected
        assert result.stderr == ""

    def test_knowledge_get_missing_file_notices_on_stderr(self, e2e_repo: Path) -> None:
        """knowledge get should keep stdout clean when the file is missing."""
        _write_knowledge_config(e2e_repo)

        result = _run(["knowledge", "get"], cwd=e2e_repo)

        assert result.returncode == 0
        assert result.stdout == ""
        assert "No knowledge file found." in result.stderr

    def test_knowledge_get_disabled_exits_cleanly(self, e2e_repo: Path) -> None:
        """knowledge get should fail with a user-facing error when disabled."""
        _write_knowledge_config(e2e_repo, enabled=False)

        result = _run(["knowledge", "get"], cwd=e2e_repo)

        assert result.returncode == 1
        assert result.stdout == ""
        assert "Knowledge capture is not enabled" in result.stderr
