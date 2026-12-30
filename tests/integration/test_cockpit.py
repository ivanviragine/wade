"""Exercise the same daily and delivery evidence over the loopback boundary."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from crossby import api
from crossby.ai_tools import account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, UsageStatus

from tests.integration import test_daily, test_delivery_status, test_pr_coordination
from tests.integration.test_daily import ORIGIN, cli, git, github, pull, result
from tests.integration.test_delivery import Host, submitted
from tests.integration.test_pr_coordination import GitHub, deliver
from wade.models.cockpit import StandupRequest
from wade.models.run import Attempt
from wade.services import cockpit
from wade.services.cockpit_server import CockpitServer
from wade.services.delivery import records, runtime

project = test_daily.project
host = test_delivery_status.host
site = test_pr_coordination.site
_RECORD = api.record_usage_attempt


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
            test_daily.pull(
                107,
                headRefName="dropped",
                state="CLOSED",
                createdAt=yesterday,
                closedAt=yesterday,
            ),
        ],
    )
    today = result("today")
    visible = {p["key"]["number"] for w in today["work"] for p in w["pulls"]}
    assert visible == {102, 103, 104, 105, 106}
    assert all("work_index" not in action for action in today["attention"])
    assert "Check the rollout" in today["attention"][0]["reason"]
    assert "/pull/101" in cli("status", "--offline")
    view = cockpit.overview(".", offline=True, quota=None)
    earlier = [c for c in view.cards if c.group == "earlier"]
    assert [p.key.number for c in earlier for p in c.work.pulls] == [101, 107]
    assert view.cards[0].action and "Check the rollout" in view.cards[0].action.reason
    assert "PR #102 merged" in view.standup.model_dump_json()
    assert "PR #101 merged" in cli("standup", "--offline", "--date", yesterday[:10])


def test_open_prs_of_others_are_listed_without_an_action(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    other = {"viewerDidAuthor": False, "headRefOid": "b" * 40, "author": {"login": "peer"}}
    rows = [
        pull(7, headRefName="open", **other),
        pull(8, headRefName="ended", state="CLOSED", **other),
        pull(9, headRefName="private/x", **other),
    ]
    github(monkeypatch, rows)
    (project / ".wade.yml").write_text("exclude: {branches: ['private/*']}\n")
    view = cockpit.overview("client", offline=False, quota=None)
    [card] = [card for card in view.cards if card.work.pulls]
    assert card.work.pulls[0].key.number == 7 and card.work.pulls[0].opened_by == "peer"
    assert card.action is None and not card.controls
    # Terminal views keep to the developer's own work.
    assert not any(work["pulls"] for work in result("status")["work"])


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
    assert card.group == "started" and card.action and "changes" in card.action.reason
    assert not any(r.events or r.checkpoint for r in card.work.local)


def test_today_groups_the_work_and_shows_its_stage(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    git("switch", "-qc", "loose")
    cli("repo", "add", "--as", "client")
    now = datetime.now().astimezone().isoformat()

    def opened(number: int, checks: str | None = "SUCCESS", **fields: Any) -> dict[str, Any]:
        head = f"{number:040x}"
        rollup = {"state": checks} if checks else None
        return test_daily.pull(
            number,
            headRefName=f"b{number}",
            headRefOid=head,
            commits={"nodes": [{"commit": {"oid": head, "statusCheckRollup": rollup}}]},
            changes={"nodes": []},
            **fields,
        )

    peer = {"viewerDidAuthor": False, "author": {"login": "peer"}}
    asked = {"nodes": [{"requestedReviewer": {"login": "dev"}}]}
    test_daily.github(
        monkeypatch,
        [
            opened(1, mergeStateStatus="CLEAN", reviewDecision="APPROVED"),
            opened(2, "FAILURE"),
            opened(3, "PENDING"),
            opened(4, None, reviewDecision="REVIEW_REQUIRED"),
            opened(5, isDraft=True),
            opened(6, mergeStateStatus="DIRTY"),
            opened(7, reviewRequests=asked, **peer),
            opened(8, **peer),
            opened(9, state="MERGED", mergedAt=now),
            opened(10, state="CLOSED", closedAt=now),
        ],
    )
    view = cockpit.overview("client", offline=False, quota=None)
    found = {c.work.pulls[0].key.number: c for c in view.cards if c.work.pulls}
    assert {n: (c.group, c.headline) for n, c in sorted(found.items())} == {
        1: ("you", "Ready to merge into feature/payments"),
        2: ("you", "CI failed"),
        3: ("started", "CI is running"),
        4: ("started", "GitHub requires a review"),
        5: ("started", "Still a draft"),
        6: ("started", "Conflicts with feature/payments"),
        7: ("you", "Open"),
        8: ("others", "Open"),
        9: ("done", "Merged"),
        10: ("done", "Closed without merging"),
    }
    names = ("Pull request", "CI", "PR review", "Merge")
    assert all(tuple(s.label for s in c.steps) == names for c in found.values())
    assert [s.state for s in found[2].steps] == ["done", "failed", "done", "next"]
    assert [s.state for s in found[1].steps] == ["done", "done", "done", "waiting"]
    # Today's commit in a checkout has no PR yet, so it is not done. It has no stages either.
    (loose,) = [c for c in view.cards if not c.work.pulls]
    assert loose.group == "started" and not loose.steps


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
    with pytest.raises(ValueError, match="Use this page's repository"):
        cockpit.standup(scoped, ".", StandupRequest(project="client"))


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


def test_usage_joins_visible_attempts_once_and_separates_session_snapshots(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    run = submitted(host)
    monkeypatch.setattr(api, "record_usage_attempt", _RECORD)
    run.phase = "parked"
    run.controller = None
    for stage, usage in (
        ("planner", api.RunUsage(scope="session", source="native", total_tokens=1500)),
        ("writer", None),
        (
            "implementation_review",
            api.RunUsage(
                scope="invocation",
                source="private",
                input_tokens=0,
                output_tokens=43,
                cached_tokens=2,
                reported_cost_usd=0,
            ),
        ),
        (
            "implementation_review",
            api.RunUsage(
                scope="invocation",
                source="native",
                output_tokens=7,
                premium_requests=1,
                tool_steps=3,
            ),
        ),
        ("docs", api.RunUsage(scope="invocation", source="unrelated", total_tokens=9999)),
    ):
        attempt = Attempt(stage=stage, participant=run.preview.recipe.writer, material="private")
        attempt.finished = datetime.now(UTC)
        attempt.outcome = "failed" if usage and usage.input_tokens == 0 else "succeeded"
        attempt.usage = usage
        if stage != "planner":
            runtime.record_usage(run.root, run.checkout, attempt)
            attempt.usage = None
        if stage != "docs":
            run.attempts.append(attempt)
    records.save(run)
    extra = run.model_copy(deep=True)
    extra.id = uuid4().hex
    extra.checkout = host.root.parent / "old"
    extra.phase = "published"
    extra.attempts = run.attempts[2:3]
    records.save(extra)
    view = cockpit.overview("client", offline=True, quota=None)
    details = cockpit.report(view, "client")
    usage = details.usage
    assert details.totals.samples == 2
    assert len(usage.entries) == 4 and usage.sessions == 1 and usage.invocations == 2
    assert usage.output.tokens == 50 and usage.output.reported == 2
    assert usage.input.tokens == 0 and usage.input.reported == 1
    assert usage.cached.tokens == 2 and usage.total.tokens is None
    assert usage.entries[0].premium_requests == 1 and usage.entries[0].tool_steps == 3
    assert usage.entries[1].reported_usd == 0 and usage.entries[1].outcome == "failed"
    assert [a.source for a in usage.entries] == ["crossby", "crossby", "missing", "local"]
    assert usage.entries[-1].total_tokens == 1500
    assert details.run_usage[run.id] == usage
    assert details.run_usage[extra.id].entries == (usage.entries[1],)
    assert "private" not in details.model_dump_json()
    assert run.attempts[0].id not in details.model_dump_json()
    assert not host.mutations

    monkeypatch.setattr(api, "query_usage_attempts", Mock(side_effect=api.UsageHistoryError()))
    fallback = cockpit.report(view, "client")
    assert fallback.usage.sessions == 1 and fallback.usage.invocations == 0
    assert "Crossby" in " ".join(fallback.gaps)
    with (host.root / ".wade.yml").open("a") as file:
        file.write("\nexclude: {tasks: ['42']}\n")
    hidden = cockpit.report(view, "client")
    assert not hidden.usage.entries and not hidden.run_usage


def test_crossby_accounts_require_an_explicit_online_request(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "only")
    reading = AccountUsage(
        status=UsageStatus.PARTIAL,
        source="PRIVATE SOURCE",
        account_key="PRIVATE ID",
        observed_at=datetime.now(UTC),
        windows=(
            api.QuotaWindow(
                name="Current week",
                used_percent=0,
                reset_label="Friday",
                pool_id="PRIVATE POOL",
                window_id="PRIVATE WINDOW",
                models=("PRIVATE MODEL",),
            ),
            api.QuotaWindow(name="Premium", used=1, limit=10, unit="requests"),
        ),
        paid_usage=(api.QuotaSpend(source="PRIVATE CHARGE", used_cents=0),),
    )
    probe = Mock(
        return_value=[
            (AIToolID.CLAUDE, reading),
            (AIToolID.CODEX, AccountUsage(status=UsageStatus.TIMED_OUT, source="PRIVATE")),
        ]
    )
    monkeypatch.setattr(account_usage, "read_account_usage", probe)
    with CockpitServer("only", offline=False, quota=None) as server:
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        thread.start()
        try:
            with httpx.Client(base_url=server.origin, trust_env=False) as client:

                def check() -> httpx.Response:
                    return client.post("/api/accounts", json={})

                assert check().status_code == 403
                client.headers.update(
                    {"Authorization": f"Bearer {server.token}", "Origin": server.origin}
                )
                assert check().status_code == 409
                assert client.post("/api/today").status_code == 200
                assert client.post("/api/accounts", json={"path": "other"}).status_code == 400
                with server.account_lock:
                    assert check().status_code == 409
                probe.assert_not_called()
                result = check()
                probe.assert_called_once_with(account_usage.USAGE_TOOLS)
                assert result.status_code == 200 and "PRIVATE" not in result.text
                claude, codex = result.json()["readings"]
                assert claude["status"] == "partial" and claude["paid_cents"] == 0
                assert claude["windows"][0]["used_percent"] == 0
                assert claude["windows"][0]["reset_label"] == "Friday"
                assert claude["windows"][1]["used"] == 1
                assert codex["status"] == "timed_out" and not codex["windows"]
                probe.side_effect = OSError("PRIVATE")
                failure = check()
                assert failure.status_code == 503 and "PRIVATE" not in failure.text
                probe.side_effect = None
                assert check().status_code == 200
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_use_a_private_origin_and_explicit_refresh(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = Mock()
    monkeypatch.setattr(account_usage, "read_account_usage", probe)
    cli("repo", "add", "--as", "only")
    marker = project / "code.py"
    marker.write_text("PRIVATE FILE")
    with CockpitServer("only", offline=True, quota=None) as server:
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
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
                assert client.post("/api/standup", json={}).status_code == 409
                response = client.post(endpoint)
                assert response.status_code == 200 and response.json()["offline"]
                assert client.post("/api/accounts", json={}).status_code == 409
                probe.assert_not_called()
                assert "code.py" in response.text and "PRIVATE FILE" not in response.text
                assert client.post("/api/report", json={"project": str(project)}).status_code == 400
                assert client.post("/api/standup", json={"project": "missing"}).status_code == 400
                assert client.post("/api/brief", json={"project": "missing"}).status_code == 400
                exact = {"project": "only", "mark": response.json()["marks"]["only"]}
                assert client.post("/api/report", json=exact).json()["totals"]["samples"] == 0
                marker.unlink()
                assert server.view and "code.py" in server.view.model_dump_json()
                assert "code.py" not in client.post(endpoint).text
                for status, error in ((400, ValueError("PRIVATE")), (500, RuntimeError("PRIVATE"))):
                    monkeypatch.setattr(cockpit, "overview", Mock(side_effect=error))
                    failure = client.post(endpoint)
                    assert failure.status_code == status and "PRIVATE" not in failure.text
                # Another tab keeps working from the last reading. Each use checks it again.
                report = {"json": exact}
                assert client.post("/api/report", **report).status_code == 200
                cli("repo", "remove", "only")
                assert client.post("/api/report", **report).status_code == 400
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
