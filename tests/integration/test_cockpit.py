"""Exercise the same daily and delivery evidence over the loopback boundary."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from tests.integration import test_daily, test_delivery_status, test_pr_coordination
from tests.integration.test_daily import cli, git, result
from tests.integration.test_pr_coordination import GitHub, deliver
from wade.services import cockpit
from wade.services.cockpit_server import CockpitServer

project = test_daily.project
host = test_delivery_status.host
site = test_pr_coordination.site


def test_today_separates_old_merges_but_keeps_fresh_evidence_and_parked_work(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add")
    cli("park", "--next", "Check the rollout")
    now = datetime.now().astimezone()
    yesterday = (now - timedelta(days=1)).isoformat()
    old = {"state": "MERGED", "createdAt": yesterday, "mergedAt": yesterday}
    update = {
        "author": {"__typename": "Bot", "login": "chatgpt-codex-connector"},
        "createdAt": yesterday,
        "updatedAt": now.isoformat(),
        "body": "<!-- codex-review-state:v1 "
        + json.dumps({"code_review": {"commit_sha": git("rev-parse", "HEAD"), "status": "running"}})
        + " -->",
    }
    test_daily.github(
        monkeypatch,
        [
            test_daily.pull(101, headRefName="done", **old),
            test_daily.pull(102, headRefName="recent", state="MERGED", mergedAt=now.isoformat()),
            test_daily.pull(103, **old),
            test_daily.pull(
                104,
                headRefName="reviewed",
                reviews={"nodes": [test_daily.review(104, submitted=now, mine=False)]},
                **old,
            ),
            test_daily.pull(105, headRefName="open", createdAt=yesterday),
            test_daily.pull(106, headRefName="bot", comments={"nodes": [update]}, **old),
        ],
    )
    today = result("today")
    visible = {p["key"]["number"] for w in today["work"] for p in w["pulls"]}
    assert visible == {102, 103, 104, 105, 106}
    assert all("work_index" not in action for action in today["attention"])
    assert "Check the rollout" in today["attention"][0]["reason"]
    assert "/pull/101" in cli("status", "--offline")
    view = cockpit.overview(".", offline=True, quota=None)
    assert [p.key.number for c in view.cards if c.earlier_merge for p in c.work.pulls] == [101]
    assert view.cards[0].action and "Check the rollout" in view.cards[0].action.reason
    assert "PR #102 merged" in view.standup.model_dump_json()
    assert "PR #101 merged" in cli("standup", "--offline", "--date", yesterday[:10])


def test_old_merge_with_unparked_edits_is_current(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add")
    yesterday = (datetime.now().astimezone() - timedelta(days=1)).isoformat()
    old = test_daily.pull(state="MERGED", createdAt=yesterday, mergedAt=yesterday)
    test_daily.github(monkeypatch, [old])
    (project / "followup.py").write_text("new work\n")
    today = result("today")
    assert any(p["key"]["number"] == 107 for w in today["work"] for p in w["pulls"])
    view = cockpit.overview(".", offline=True, quota=None)
    (card,) = [c for c in view.cards if c.work.pulls]
    assert not card.earlier_merge and card.action and "changes" in card.action.reason
    assert not any(r.events or r.checkpoint for r in card.work.local)


def test_mixed_daily_work_matches_cli_without_launch_or_write(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    git("switch", "-qc", "feature/checkout")
    test_daily.clickup(monkeypatch, status="In Progress")
    test_daily.connect()
    test_daily.github(monkeypatch, [test_daily.pull()])
    (project / "code.py").write_text("PRIVATE WORK")
    result("link", "PAY-142")
    result("park", "--next", "Try a second worker")

    manual = project.parent / "my notes"
    git("clone", "-q", "--local", str(project), str(manual))
    monkeypatch.chdir(manual)
    cli("repo", "add", "--as", "notes", "--no-hooks")
    (manual / "draft.md").write_text("PRIVATE NOTES")
    before = git("status", "--porcelain")
    today = result("today")
    standup = result("standup")
    view = cockpit.overview(None, offline=False, quota=None)
    assert [c.action.model_dump(mode="json") for c in view.cards if c.action] == today["attention"]
    assert [line.model_dump(mode="json") for line in view.standup.observed] == standup["observed"]
    assert [c.subject for c in view.cards if c.action] == [a["subject"] for a in today["attention"]]
    [client] = [c.work for c in view.cards if c.work.project == "client"]
    assert client.suggestion == "In Review" and client.pulls[0].key.number == 107
    assert (
        client.local[0].checkpoint
        and client.local[0].checkpoint.next_action == "Try a second worker"
    )
    assert any(c.work.project == "notes" and not c.work.task for c in view.cards)
    assert "draft.md" in view.model_dump_json() and "PRIVATE" not in view.model_dump_json()
    assert any("no hook coverage" in s.gaps for s in view.standup.coverage)
    assert before == git("status", "--porcelain")
    scoped = cockpit.overview(".", offline=True, quota="claude/claude-opus-5.5")
    assert scoped.quota and scoped.quota.state == scoped.availability.state == "offline"
    assert {card.work.project for card in scoped.cards} == {"notes"}
    with pytest.raises(ValueError, match="Refresh"):
        cockpit.report(scoped, "client")


def test_task_details_join_only_the_matching_review_reports(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    run = deliver(site, monkeypatch)
    assert run.head
    site.codex(run.head)
    before = site.host.saved()
    requests = site.requests.copy()
    view = cockpit.overview("client", offline=False, quota=None)
    details = cockpit.report(view, "client")
    assert details.totals.delivered == 1 and details.totals.attempts
    assert list(details.reviews) == [run.id]
    assert [r.stage for r in details.reviews[run.id]] == [
        "plan_review",
        "implementation_review",
        "pr_review",
    ]
    assert details.reviews[run.id][1].result == "clean"
    assert "prompt" not in details.model_dump_json()
    assert site.host.saved() == before and site.requests == requests
    assert site.host.mutations == ["createPullRequest"]


def test_use_a_private_origin_and_explicit_refresh(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "only")
    marker = project / "code.py"
    marker.write_text("PRIVATE FILE")
    with CockpitServer("only", offline=True, quota=None) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            assert server.server_address[0] == "127.0.0.1"
            assert server.url == f"{server.origin}/#{server.token}"
            with httpx.Client(base_url=server.origin, trust_env=False) as client:
                for file in ["/", "/app.css", "/app.js", "/wade.png"]:
                    res = client.get(file)
                    assert res.status_code == 200 and "no-store" in res.headers["cache-control"]
                    assert "frame-ancestors 'none'" in res.headers["content-security-policy"]
                    assert server.token.encode() not in res.content
                    assert b"code.py" not in res.content
                    if file == "/":
                        assert 'rel="icon" href="/wade.png"' in res.text
                        assert '<img src="/wade.png"' in res.text
                        assert 'aria-label="Color theme"' in res.text
                        for choice in ("System", "Light", "Dark"):
                            assert f">{choice}</option>" in res.text
                    elif file == "/wade.png":
                        assert res.headers["content-type"] == "image/png"
                        logo = Path(__file__).resolve().parents[2] / "assets" / "wade.png"
                        assert res.content == logo.read_bytes()
                endpoint = "/api/today"
                assert client.get(endpoint).status_code == 404
                assert client.get("/.git/config").status_code == 404
                assert client.post(endpoint).status_code == 403
                client.headers["Authorization"] = f"Bearer {server.token}"
                assert client.post(endpoint).status_code == 403
                client.headers["Origin"] = server.origin
                for name, value in (
                    ("Host", "elsewhere"),
                    ("Origin", "https://elsewhere"),
                    ("Authorization", "Bearer wrong"),
                ):
                    assert client.post(endpoint, headers={name: value}).status_code == 403
                assert server.view is None
                assert client.post("/api/unknown").status_code == 404
                assert client.post("/api/report", json={"project": "only"}).status_code == 409
                response = client.post(endpoint)
                assert response.status_code == 200 and response.json()["offline"]
                assert "code.py" in response.text and "PRIVATE FILE" not in response.text
                assert client.post("/api/report", json={"project": str(project)}).status_code == 400
                assert (
                    client.post("/api/report", json={"project": "only"}).json()["totals"]["samples"]
                    == 0
                )
                marker.unlink()
                assert server.view and "code.py" in server.view.model_dump_json()
                assert "code.py" not in client.post(endpoint).text
                for status, error in ((400, ValueError("PRIVATE")), (500, RuntimeError("PRIVATE"))):
                    monkeypatch.setattr(cockpit, "overview", Mock(side_effect=error))
                    failure = client.post(endpoint)
                    assert failure.status_code == status and "PRIVATE" not in failure.text
                    assert server.view is None
        finally:
            server.shutdown()
            thread.join(timeout=5)
    assert not thread.is_alive()


def test_ui_command_opens_once_and_can_print_only(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = threading.Event()

    def open_and_wait(url: str) -> bool:
        # A foreground browser may wait for the first response before returning.
        if httpx.get(url, timeout=3, trust_env=False).status_code == 200:
            ready.set()
        return True

    def serve(server: CockpitServer) -> None:
        server.timeout = 3
        server.handle_request()
        assert ready.wait(3)
        raise KeyboardInterrupt

    opened = Mock(side_effect=open_and_wait)
    monkeypatch.setattr("webbrowser.open", opened)
    monkeypatch.setattr(CockpitServer, "serve_forever", Mock(side_effect=KeyboardInterrupt))
    assert "TOOL/MODEL" in cli("ui", "--quota", "invalid", ok=False)
    assert "repo add" in cli("ui", "--repo", ".", ok=False)
    first = cli("ui", "--offline", "--no-open").splitlines()[-1]
    opened.assert_not_called()
    monkeypatch.setattr(CockpitServer, "serve_forever", serve)
    second = cli("ui", "--offline").splitlines()[-1]
    opened.assert_called_once_with(second)
    assert first.startswith("http://127.0.0.1:") and first != second
