"""Locate project files. The version 3 schema and parser live in recipes."""

from __future__ import annotations

from pathlib import Path

import yaml

CONFIG_FILENAME = ".wade.yml"


class ConfigError(Exception):
    """Raised when .wade.yml cannot be parsed or has invalid structure."""


def find_config_file(start: Path | None = None) -> Path | None:
    """Find the nearest .wade.yml without leaving the current Git checkout.

    Returns the path to the config file, or None if not found.
    """
    current = (start or Path.cwd()).resolve()

    while True:
        candidate = current / CONFIG_FILENAME
        # A broken link is still an explicit local choice. Report it instead of
        # accidentally loading settings from a parent checkout.
        if candidate.is_symlink() or candidate.exists():
            return candidate
        parent = current.parent
        if parent == current or (current / ".git").exists():
            break
        current = parent

    return None


def is_delivery_file(path: Path) -> bool:
    """Recognize an optional tracker configuration during personal discovery."""
    try:
        return is_delivery_data(path.read_bytes())
    except OSError:
        return False


def is_delivery_data(contents: bytes) -> bool:
    try:
        raw = yaml.safe_load(contents)
    except (yaml.YAMLError, UnicodeError):
        return False
    return isinstance(raw, dict) and raw.get("version") == 3
