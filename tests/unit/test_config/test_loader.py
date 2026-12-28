"""Walk-up discovery for local config checks."""

from pathlib import Path

from wade.config.loader import find_config_file


class TestFindConfigFile:
    def test_finds_in_current(self, tmp_path: Path) -> None:
        config = tmp_path / ".wade.yml"
        config.write_text("version: 2\n")
        assert find_config_file(tmp_path) == config

    def test_finds_in_parent(self, tmp_path: Path) -> None:
        config = tmp_path / ".wade.yml"
        config.write_text("version: 2\n")
        child = tmp_path / "src" / "app"
        child.mkdir(parents=True)
        assert find_config_file(child) == config

    def test_returns_none_when_missing(self, tmp_path: Path) -> None:
        assert find_config_file(tmp_path) is None
