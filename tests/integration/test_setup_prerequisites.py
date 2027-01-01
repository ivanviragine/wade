"""The same Crossby inspection should cover both WADE setup flows."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from click import unstyle

from tests.integration import test_daily
from tests.integration.test_daily import cli
from wade.services import personal, prerequisites

project = test_daily.project


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> Mock:
    crossby = Mock()
    crossby.inspect_setup.return_value = {
        "product": "wade",
        "platform": "Linux",
        "features": {"delivery": {"state": "blocked", "detail": "Missing AI tool"}},
    }
    crossby.format_setup.return_value = "Local work available\nDelivery blocked"
    monkeypatch.setattr(prerequisites, "import_module", lambda _: crossby)
    return crossby


def test_project_check_without_registry_or_checkout(
    project: Path, checks: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(project.parent)
    report = cli("init", "--ai", "codex", "--check-only", "--accounts", "--json")
    assert json.loads(report) == checks.inspect_setup.return_value
    checks.inspect_setup.assert_called_once_with(
        project.parent, product="wade", accounts=True, versions=True, tools=["codex"]
    )
    assert not (project.parent / ".wade.yml").exists()
    assert not (Path.home() / ".wade").exists()


def test_personal_check_never_registers(project: Path, checks: Mock) -> None:
    report = cli("repo", "add", str(project), "--no-hooks", "--check-only", "--json")
    assert json.loads(report) == checks.inspect_setup.return_value
    checks.inspect_setup.assert_called_once_with(
        project, product="wade", accounts=False, versions=True, tools=None
    )
    assert not (Path.home() / ".wade").exists()
    error = cli("repo", "add", ".", "--json", ok=False)
    assert "Use --json with --check-only." in unstyle(error)
    assert not personal.registry().projects


def test_unavailable_delivery_allows_draft_and_registration(project: Path, checks: Mock) -> None:
    output = cli("init", "--ai", "codex", "--check", "make test", "--yes")
    assert "Delivery blocked" in output and "make test" in output
    assert (project / ".wade.yml").exists()
    checks.inspect_setup.assert_called_once_with(
        project, product="wade", accounts=False, versions=False, tools=["codex"]
    )
    assert "Local work available" in cli("repo", "add", ".", "--no-hooks")
    assert personal.registry().projects[0].root == project


def test_old_library_is_explicit_and_never_claims_readiness(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = Mock(side_effect=ModuleNotFoundError(name="crossby.prerequisites"))
    monkeypatch.setattr(prerequisites, "import_module", missing)
    report = json.loads(cli("init", "--check-only", "--json", ok=False))
    assert "Update the Crossby library" in report["error"]
    missing.assert_called_once_with("crossby.prerequisites")
    assert not (project / ".wade.yml").exists()
    assert "Update the Crossby library" in cli("init", "--ai", "codex", "--yes")
    assert (project / ".wade.yml").exists()


def test_failed_probe_is_actionable_and_does_not_expose_provider_output(
    project: Path, checks: Mock
) -> None:
    checks.inspect_setup.side_effect = OSError("private detail")
    report = cli("init", "--check-only", "--accounts", "--json", ok=False)
    assert "private detail" not in report
    assert "Could not inspect" in json.loads(report)["error"]
