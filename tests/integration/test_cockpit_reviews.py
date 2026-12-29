"""An incoming request never becomes permission to start or post a review."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from tests.integration import test_daily
from wade.config.loader import ConfigError
from wade.models.activity import Exclusions
from wade.services import cockpit, cockpit_reviews

project = test_daily.project


def test_first_visit_explains_registration_and_setup(project: Path) -> None:
    output = test_daily.cli("today", "--offline")
    assert "wade repo add" in output
    assert "No actionable work" not in output
    missing = test_daily.cli("check-config", ok=False)
    assert "CONFIG_NOT_FOUND" in missing and "wade init" in missing


def test_preview_uses_the_registered_pr_and_rechecks_its_head(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_daily.git("remote", "add", "origin", test_daily.ORIGIN)
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    row = test_daily.pull(
        baseRefOid="abc",
        viewerDidAuthor=False,
        reviewRequests={"nodes": [{"requestedReviewer": {"login": "dev"}}]},
    )
    inspect = test_daily.github(monkeypatch, [row])
    view = cockpit.overview(None, offline=False, quota=None)
    [card] = [c for c in view.cards if c.work.pulls]
    [pull] = card.work.pulls
    inspect.reset_mock()
    preview = Mock(return_value="No posting")
    monkeypatch.setattr(cockpit_reviews.magoo, "preview_request", preview)
    request = dict(
        project="client",
        mark=view.marks["client"],
        card=card.key,
        head=pull.head,
        number=pull.key.number,
    )

    def send(**changes: object) -> str:
        body = json.dumps({**request, **changes}).encode()
        return cockpit_reviews.respond(None, view, body, offline=False).command

    for change in (
        {"head": "wrong"},
        {"number": 8},
        {"mark": "12345678"},
        {"url": "https://wrong"},
    ):
        with pytest.raises(ConfigError):
            send(**change)
    inspect.assert_not_called()
    assert send() == "magoo ui --pr https://github.com/acme/client/pull/107"
    preview.assert_called_once()
    assert preview.call_args.args[0] == project
    assert preview.call_args.args[1].key == pull.key
    for changes in (
        {"headRefOid": "changed"},
        {"reviewRequests": {"nodes": [{"requestedReviewer": {"login": "other"}}]}},
    ):
        test_daily.github(monkeypatch, [{**row, **changes}])
        with pytest.raises(ConfigError):
            send()
    for rules in (
        Exclusions(branches=(pull.base,)),
        Exclusions(tasks=("99",)),
        Exclusions(lists=("list",)),
    ):
        view.rules["client"] = rules
        monkeypatch.setattr(cockpit_reviews.personal, "exclusions", Mock(return_value=rules))
        partial = {"nodes": [], "pageInfo": {"hasNextPage": True}}
        test_daily.github(monkeypatch, [{**row, "closingIssuesReferences": partial}])
        with pytest.raises(ConfigError):
            send()
    preview.assert_called_once()


def test_linked_reviews_only_display_pending_metadata(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_daily.connect()
    view = cockpit.overview(None, offline=True, quota=None)
    body = json.dumps(dict(project="client", mark=view.marks["client"])).encode()
    monkeypatch.setattr(cockpit_reviews.shutil, "which", lambda name: "/bin/" + name)

    def history(args: list[str], *, cwd: Path, timeout: float) -> subprocess.CompletedProcess[str]:
        assert cwd == project and args[1:] == ["runs", "--worktrees", "--json"]
        runs = [
            dict(store="abcdef6789", run=i, status=s, title="private")
            for i, s in enumerate(("done", "draft", "waiting"), 1)
        ]
        return subprocess.CompletedProcess(args, 0, json.dumps({"runs": runs, "version": 2}))

    monkeypatch.setattr(cockpit_reviews.process, "run_project_command", history)
    result = cockpit_reviews.respond(None, view, body, offline=True)
    assert "#1" not in result.message and "private" not in result.message
    assert result.message.count("#2") == result.message.count("#3") == 1
    rules = Exclusions(branches=("private-*",))
    monkeypatch.setattr(cockpit_reviews.personal, "exclusions", lambda p: rules)
    with pytest.raises(ConfigError):
        cockpit_reviews.respond(None, view, body, offline=True)
    view.rules["client"] = rules
    read = Mock()
    monkeypatch.setattr(cockpit_reviews.process, "run_project_command", read)
    assert "hidden" in cockpit_reviews.respond(None, view, body, offline=True).message
    read.assert_not_called()
