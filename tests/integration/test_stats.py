"""Observe real run records without operating on them or on a real tracker."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from crossby import api

from tests.integration import test_delivery, test_delivery_status, test_pr_coordination
from tests.integration.delivery_project import PR, git
from tests.integration.test_delivery import Host, invoke, submitted
from tests.integration.test_pr_coordination import GitHub, deliver
from wade.models.outcomes import Statistics
from wade.models.run import Attempt
from wade.providers import published
from wade.services.delivery import records, runtime

host = test_delivery.host
site = test_pr_coordination.site
_RECORD = api.record_usage_attempt


def stats(*args: str) -> Statistics:
    return Statistics.model_validate_json(invoke("stats", "--json", *args))


def test_real_crossby_join_failed_retry_interruption_and_shared_attempt(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(host)
    monkeypatch.setattr(api, "record_usage_attempt", _RECORD)
    writer = run.preview.recipe.writer
    for cost in (0.0, 0.18):
        attempt = Attempt(stage="writer", participant=writer, material="same input")
        attempt.outcome = "failed" if not cost else "succeeded"
        attempt.finished = datetime.now(UTC)
        attempt.usage = api.RunUsage(scope="invocation", source="native", reported_cost_usd=cost)
        runtime.record_usage(run.root, run.checkout, attempt)
        attempt.usage = None
        run.attempts.append(attempt)
    # A third party can't supply this run's missing cost just by sharing a model.
    extra = Attempt(stage="docs", participant=writer, material="unrelated")
    extra.outcome = "failed"
    extra.finished = datetime.now(UTC)
    extra.usage = api.RunUsage(scope="invocation", source="other", reported_cost_usd=100)
    runtime.record_usage(run.root, run.checkout, extra)
    assert len(api.query_usage_attempts(project=run.root).attempts) == 3
    run.attempts.append(Attempt(stage="writer", participant=writer, material="same input"))
    run.controller = None
    run.phase = "parked"
    records.save(run)
    other = run.model_copy(deep=True)
    other.id = uuid4().hex
    other.attempts = [run.attempts[0]]
    records.save(other)
    monkeypatch.chdir(run.checkout)
    report = stats("--offline")
    assert report.totals.samples == 2 and report.totals.attempts == 3
    assert report.totals.delivered == 0 and report.totals.missing_elapsed == 2
    assert report.totals.reported_usd == 0.18 and report.totals.missing_cost == 1
    assert report.totals.failed_attempts == 2
    assert report.attempts[0].usage and report.attempts[0].usage.reported_cost_usd == 0
    assert [a.outcome for a in report.attempts] == ["failed", "succeeded", "interrupted"]
    assert [a.source for a in report.attempts] == ["crossby", "crossby", "missing"]
    assert report.comparisons[0].attempts == 3
    text = invoke("stats")
    assert "same input" not in report.model_dump_json() and "n=2" in text
    assert "\\n" not in text and "0.1800" in text and "cost for 1/3" in text
    assert not host.mutations


def test_review_state_follows_exact_head_and_identity(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch, reviewers="reviewers: [pat], bots: [codex]")
    assert run.head
    site.codex("a" * 40)
    site.review("Pat", run.head)
    original = list(site.requests)
    report = stats()
    sample = report.samples[0]
    assert sample.delivered and sample.elapsed_seconds and not sample.had_plan
    assert sample.pr == PR and sample.downstream and sample.downstream.state == "open"
    plan, implementation, published_review = sample.reviews
    assert plan.result == "skipped"
    assert implementation.result == "clean" and implementation.rounds == 1
    assert published_review.rounds == 1 and published_review.result == "pending"
    assert published_review.reviewers == {"github/pat": "approved", "bot/codex": "pending"}
    site.codex(run.head)
    test_delivery_status.merge(site.host)
    report = stats()
    assert report.totals.merged_unchanged == 1
    assert report.samples[0].reviews[-1].result == "approved"
    assert {row.stage for row in report.comparisons if row.dimension == "pair"} == {
        "implementation_review",
        "pr_review",
    }
    assert all(r.completed_reviews == 1 for r in report.comparisons if r.dimension == "reviewer")
    site.host.pull.update(id="another")
    report = stats()
    assert report.totals.missing_outcome == 1 and report.totals.merged_unchanged == 0
    assert report.samples[0].reviews[-1].result == "pending"
    assert "identity" in " ".join(report.gaps)
    assert site.requests == original and site.host.mutations == ["createPullRequest"]


def test_newer_head_and_renamed_target_do_not_claim_the_original_merge(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    git(run.checkout, "commit", "--allow-empty", "-m", "Later correction")
    git(run.checkout, "push", "origin", f"HEAD:refs/heads/{run.branch}")
    site.host.pull.update(
        state="MERGED",
        mergedAt=datetime.now(UTC).isoformat(),
        mergeCommit={"oid": "a" * 40},
        baseRefName="trunk",
    )
    site.truncated = True
    report = stats()
    current = report.samples[0].downstream
    assert current and current.changed_head and current.changed_base and current.state == "merged"
    assert report.totals.changed == 1 and not report.totals.merged_unchanged
    assert "partial" in " ".join(report.gaps)
    assert records.load(run.common, run.id) == run


def test_missing_sources_and_excluded_work(
    site: GitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run = deliver(site, monkeypatch)
    monkeypatch.chdir(tmp_path)
    run.attempts[0].usage = api.RunUsage(scope="session", source="local", reported_cost_usd=0)
    records.save(run)
    read = Mock(side_effect=ValueError("not authorized"))
    monkeypatch.setattr(published, "inspect", read)
    monkeypatch.setattr(api, "query_usage_attempts", Mock(side_effect=api.UsageHistoryError()))
    report = stats("--repo", str(run.root), "--offline")
    read.assert_not_called()
    assert report.totals.reported_usd == 0 and report.totals.missing_cost == 1
    assert report.totals.missing_outcome == 1 and not report.samples[0].downstream
    assert "Crossby" in " ".join(report.gaps)
    assert "GitHub unavailable" in " ".join(stats("--repo", str(run.root)).gaps)
    read.assert_called_once_with(PR)
    with (run.root / ".wade.yml").open("a") as file:
        file.write("\nexclude:\n  tasks: ['42']\n")
    assert not stats("--repo", str(run.root)).samples
    read.assert_called_once()


def test_external_review_request_and_reply_cost_no_round(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch, required=False, quick=True)
    assert run.head and not site.requests
    site.comments.append(
        {
            "createdAt": test_pr_coordination.NOW,
            "author": {"login": "pat"},
            "body": f"@codex review\n<!-- wade:review {run.head} -->",
        }
    )
    report = stats()
    review = report.samples[0].reviews[-1]
    assert review.result == "pending" and review.reviewers["bot/codex"] == "pending"
    assert review.rounds == 0
    site.review("Jules", run.head)
    assert stats().samples[0].reviews[-1].result == "pending"
    site.codex(run.head)
    result = stats().samples[0].reviews[-1]
    assert result.result == "approved" and result.rounds == 0
    assert result.reviewers == {"bot/codex": "clean", "github/jules": "approved"}
    site.review("Alex", run.head, state="COMMENTED")
    after_comment = stats().samples[0].reviews[-1]
    assert after_comment.reviewers["github/alex"] == "commented"
    assert after_comment.result == "approved"
    assert not site.requests and not records.pr_budget(PR, None).heads
