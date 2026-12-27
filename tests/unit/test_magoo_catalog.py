"""Only validate named public recipe metadata for the settings inspector."""

import json
import subprocess
from pathlib import Path

import pytest

from wade.services.delivery import magoo


@pytest.mark.parametrize("name", ["quick", ".magoo/recipes/draft.yml"])
def test_catalog_has_no_draft_paths(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def invoke(root: Path, *args: str, timeout: int) -> subprocess.CompletedProcess[str]:
        assert root == tmp_path and args == ("recipe", "list", "--details")
        data = {
            "schema_version": 1,
            "recipes": [
                {
                    "name": name,
                    "source": "starters",
                    "description": "Example",
                    "priority": "P1",
                    "rigor": "strict",
                    "confidence": 80,
                    "seats": [],
                }
            ],
        }
        return subprocess.CompletedProcess(args, 0, json.dumps(data))

    monkeypatch.setattr(magoo, "_invoke", invoke)
    assert [row.name for row in magoo.recipes(tmp_path)] == (["quick"] if name == "quick" else [])


def test_missing_catalog_keeps_manual_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(magoo.shutil, "which", lambda name: None)
    assert magoo.recipes(tmp_path) == ()
