"""An incoming request never becomes permission to start or post a review."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from tests.integration import test_daily
from wade.config.loader import ConfigError
from wade.services import cockpit, cockpit_reviews

project = test_daily.project


def test_preview_uses_the_registered_pr_and_rechecks_its_head(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_daily.git("remote", "add", "origin", test_daily.ORIGIN)
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    row = test_daily.pull(
        viewerDidAuthor=False, reviewRequests={"nodes": [{"requestedReviewer": {"login": "dev"}}]}
    )
    test_daily.github(monkeypatch, [row])
    view = cockpit.overview(None, offline=False, quota=None)
    [card] = [c for c in view.cards if c.work.pulls]
    [pull] = card.work.pulls
    health = Mock(requested=("dev",), base_head="abc")
    health.pr = pull.model_copy(update={"state": "OPEN", "draft": False})
    inspect = Mock(return_value=health)
    preview = Mock(return_value="No posting")
    monkeypatch.setattr(cockpit_reviews.published, "inspect", inspect)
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
    preview.assert_called_once_with(project, health)
    health.pr = health.pr.model_copy(update={"head": "changed"})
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
            dict(store="abcdef6789", run=i, status=s)
            for i, s in enumerate(("done", "draft", "waiting"), 1)
        ]
        return subprocess.CompletedProcess(args, 0, json.dumps({"runs": runs}))

    monkeypatch.setattr(cockpit_reviews.process, "run_project_command", history)
    result = cockpit_reviews.respond(None, view, body, offline=True)
    assert "#1" not in result.message
    assert result.message.count("#2") == result.message.count("#3") == 1
