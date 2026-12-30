"""Observe real run records without operating on them or on a real tracker."""

from __future__ import annotations

import json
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
from wade.models.config import ProviderID
from wade.models.continuity import TaskKey
from wade.models.outcomes import Statistics
from wade.models.run import Attempt
from wade.providers import published
from wade.services.delivery import planning, records, runtime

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
    receipt = json.loads(invoke("stats", "--by-task", "--offline", "--json"))
    assert receipt["reported_usd"] == "0.18"
    assert receipt["groups"][0]["direct"] == 3
    assert receipt["groups"][0]["direct_priced"] == 2
    assert "direct priced" in invoke("stats", "--by-task", "--offline")
    assert (
        json.loads(invoke("stats", "--by-pr", "--offline", "--json"))["groups"][0]["bucket"]
        == "unassigned"
    )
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
    assert report.totals.reported_usd is None and report.totals.missing_cost == 2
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
    site.review("me", run.head, state="COMMENTED")  # Author answering a thread.
    site.review("Alex", run.head, state="COMMENTED")
    after_comment = stats().samples[0].reviews[-1]
    assert "github/me" not in after_comment.reviewers
    assert after_comment.reviewers["github/alex"] == "commented"
    assert after_comment.result == "approved"
    assert not site.requests and not records.pr_budget(PR, None).heads


def test_shared_attempt_prefers_completed_then_latest_receipt_for_all_rows(host: Host) -> None:
    work = submitted(host)
    work.controller = None
    attempt = Attempt(
        stage="implementation_review",
        participant=work.preview.recipe.writer,
        head="a" * 40,
        material="same",
        round=1,
    )
    attempt.finished = datetime.now(UTC)
    attempt.outcome = "failed"
    work.attempts = [attempt]
    records.save(work)
    later = work.model_copy(deep=True)
    later.id = uuid4().hex
    later.attempts[0].finished = datetime.now(UTC)
    later.attempts[0].outcome = "succeeded"
    later.attempts[0].assessment = test_delivery.PASS
    later.attempts[0].usage = api.RunUsage(
        scope="invocation", source="native", reported_cost_usd=0.25
    )
    records.save(later)
    newest = later.model_copy(deep=True)
    newest.id = uuid4().hex
    newest.attempts[0].finished = None
    newest.attempts[0].outcome = "running"
    newest.attempts[0].usage = None
    newest.attempts[0].assessment = None
    records.save(newest)
    report = stats("--offline")
    assert report.totals.attempts == 1 and report.totals.reported_usd == 0.25
    assert report.totals.failed_attempts == 0 and len(report.samples) == 3
    assert {s.reviews[1].result for s in report.samples} == {"clean"}


def test_inline_plan_uses_its_owning_clickup_delivery_visibility(host: Host) -> None:
    run = submitted(host)
    run.preview = run.preview.model_copy(
        update={
            "key": TaskKey(provider=ProviderID.CLICKUP, scope="team", task_id="42"),
            "list_id": "permitted",
            "custom_id": "PAY-142",
        }
    )
    run.phase = "planning"
    records.save(run)
    plan = planning._existing(run.root, run.common, run.preview, run)
    plan.attempts = [Attempt(stage="planner", participant=run.preview.recipe.writer, material="")]
    records.save(plan)
    config = run.root / ".wade.yml"
    original = config.read_text()
    config.write_text(original + "\nexclude: {lists: [another]}\n")
    report = stats("--offline")
    assert report.totals.samples == 1 and report.totals.attempts == 1
    assert not any("withheld" in gap for gap in report.gaps)
    config.write_text(original + "\nexclude: {lists: [permitted]}\n")
    assert not stats("--offline").samples


def test_checkout_exclusion_hides_delivery_even_before_pr_reads(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    inspect = Mock(side_effect=AssertionError("excluded PR must stay private"))
    monkeypatch.setattr(published, "inspect", inspect)
    original = (run.root / ".wade.yml").read_text()
    ref = "refs/remotes/origin/integration"
    before = git(run.root, "rev-parse", ref).strip()
    test_delivery.change_base(site.host, ".wade.yml", original + "\nexclude: {tasks: ['42']}\n")
    # The checkout excludes the task, even with an older remote-tracking ref.
    git(run.root, "update-ref", ref, before)
    assert not stats().samples
    assert not stats("--offline").samples
    assert git(run.root, "rev-parse", ref).strip() == before
    inspect.assert_not_called()
    git(run.root, "fetch", "origin", "refs/heads/integration:" + ref)
    assert not stats("--offline").samples
    (run.root / ".wade.yml").write_text(original)
    assert stats("--offline").samples


def test_offline_can_use_checkout_settings_without_fetching_a_missing_target(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(host)
    git(run.root, "update-ref", "-d", "refs/remotes/origin/integration")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "")
    report = stats("--offline")
    assert [sample.id for sample in report.samples] == [run.id]
    assert any("base" in gap for gap in report.gaps)
    assert "base" in invoke("stats", "--offline")


def test_incomplete_plan_is_a_completed_review_but_not_clean(host: Host) -> None:
    from tests.integration import test_planning

    partial = test_planning.CLEAN.model_copy(update={"covers_task": False})
    host.review.return_value = test_delivery.response(partial)
    assert "Incomplete coverage" in invoke(
        "plan", "--issue", "42", "--from", test_planning.file(host)
    )
    assert test_planning.saved(host).phase == "blocked"

    report = stats("--offline")
    review = report.samples[0].reviews[0]
    assert review.result == "incomplete coverage" and review.blockers == 0
    assert report.attempts[0].covers_task is False
    assert any(c.completed_reviews == 1 for c in report.comparisons)


@pytest.mark.parametrize("decision", ["missing", "updated"])
def test_doc_gap_is_reported_without_inventing_a_finding(
    host: Host, monkeypatch: pytest.MonkeyPatch, decision: str
) -> None:
    mismatch = test_delivery.PASS.model_copy(update={"docs": decision})
    host.review.return_value = test_delivery.response(mismatch)
    test_delivery.fake_writer(
        host.root, monkeypatch, f"echo first > fix.py\n{test_delivery.SUBMIT} > ../first\n"
    )
    invoke("implement", "42")
    assert host.saved().repairs == 0
    report = stats("--offline")
    review = report.samples[0].reviews[1]
    assert review.result == "clean" and review.blockers == 0
    (call,) = [a for a in report.attempts if a.stage == "implementation_review"]
    assert call.outcome == "succeeded" and call.docs == decision and call.docs_valid is False
    assert review.reviewers[call.actor] == review.result
