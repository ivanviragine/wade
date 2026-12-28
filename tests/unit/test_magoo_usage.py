"""Optional measurements are independent of a verified review and its frozen price."""

from decimal import Decimal
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest

from wade.models.magoo import History, MagooReview, Preview, Target
from wade.services import outcomes
from wade.services.delivery import magoo


@pytest.fixture
def receipt(tmp_path: Path) -> MagooReview:
    target = Target(
        kind="branch",
        label="feature",
        base="main",
        checkout_revision="head",
        base_revision="base",
        files_changed=1,
        diff_sha256="1" * 64,
        material_digest="2" * 64,
        omissions=0,
        pull_request=None,
    )
    plan = Preview(
        root=str(tmp_path.resolve()),
        inputs_digest="abcd",
        plan_id="1234",
        recipe="standard",
        seats=(),
        provider_overrides={},
        max_sessions=10,
        mcp_digests={},
        related_repositories=(),
        require_baseline_isolation=False,
        target=target,
        prior=2,
        turn_timeout=60,
        post="never",
        repo_workspace="owned",
        refusals=(),
    )
    return MagooReview(plan=plan, owner=1, run_id=3, method_version="1.15")


@pytest.fixture
def row(receipt):
    summary = dict(
        version=1,
        owner="magoo",
        segment="review",
        run=3,
        revision=11,
        frozen=True,
        scope="invocation",
        source="owner",
        returned=2,
        refused=1,
        uncertain=1,
        outcomes={"failed": 1, "succeeded": 1},
        basis="list",
        metrics={
            "reported_cost_usd": dict(amount="0.0001", reported=1, unit="USD"),
            "input_tokens": dict(amount="750", reported=2, unit="tokens"),
            "private-name": dict(amount="0", reported=1, unit="tokens"),
        },
    )
    return History(
        run=3,
        recipe="standard",
        prior=2,
        target=receipt.plan.target,
        usage_summary_v1=summary,
        usage={"count": 9, "tokens_by_tool": {}, "reported_cost_usd": 20},
        phases={"reviewer": dict(summary, segment="reviewer"), "private-id": summary},
        preview=dict(usd=3, cost_samples=1, seconds=4, samples=2),
        impact=dict(
            claims=3,
            confirmed_claims=2,
            dropped_claims=1,
            findings={"resolved": 2},
            prior=2,
            withheld=0,
            rechecked={"private-id": "resolved", "F2": "resolved"},
        ),
        follow_up=dict(summary, segment="follow_up", frozen=False, revision=12),
    )


def test_partial_calls_and_rechecked_findings_are_aggregated(receipt, row):
    magoo._capture(receipt, row)
    assert receipt.sessions.count == 3 and not receipt.sessions.fully_priced
    info = receipt.details
    assert list(info.phases) == ["reviewer"]
    activity = info.phases["reviewer"]
    assert activity.unsuccessful == activity.uncertain == activity.refused == 1
    assert activity.metrics["input_tokens"].reported == 2
    assert activity.metrics["reported_cost_usd"].amount == Decimal("0.0001")
    assert info.impact.rechecked == {"resolved": 2}
    assert info.preview.usd is None and info.preview.seconds == 4
    assert "private" not in info.model_dump_json()
    assert MagooReview.model_validate_json(receipt.model_dump_json(), strict=True) == receipt


@pytest.mark.parametrize(
    "wrong",
    [
        {"revision": 10},
        {"revision": "11"},
        {"refused": 2},
        {"uncertain": 2},
        {"segment": "review"},
        {"owner": "comitia"},
        {"frozen": False},
        {"run": 4},
        {"outcomes": {}},
        {"version": 2},
        {"metrics": {}},
        {"scope": "session"},
    ],
)
def test_unrelated_or_malformed_fields_do_not_replace_a_price(receipt, row, wrong):
    row.phases["reviewer"].update(wrong)
    row.impact["prior"] = 1
    row.preview["samples"] = -1
    row.follow_up["revision"] = 10
    row.usage = "malformed"
    magoo._capture(receipt, row)
    assert receipt.sessions.reported_cost_usd == 0.0001
    assert not receipt.details.phases
    assert (
        not receipt.details.impact and not receipt.details.preview and not receipt.details.follow_up
    )


@pytest.mark.parametrize("summary", [None, {}, "missing"])
def test_modern_report_never_uses_legacy_price(tmp_path, monkeypatch, receipt, row, summary):
    row.usage_summary_v1 = summary
    payload = row.model_dump_json(exclude={"usage_summary_v1"} if summary == "missing" else set())
    call = Mock(return_value=CompletedProcess([], 0, payload))
    monkeypatch.setattr(magoo, "_invoke", call)
    history = magoo._history(tmp_path, receipt)
    assert history is not None  # The recheck still has a verified target.
    magoo._capture(receipt, history)
    assert not receipt.sessions and not receipt.details
    assert call.call_count == 1


def test_refresh_matches_checkout_target_and_saved_snapshot(tmp_path, monkeypatch, receipt, row):
    magoo._capture(receipt, row)
    call = Mock(return_value=CompletedProcess([], 0, row.model_dump_json()))
    monkeypatch.setattr(magoo, "_invoke", call)
    assert not magoo.refresh(tmp_path.parent, receipt)
    call.assert_not_called()
    receipt.details = None  # A previous WADE saved only the frozen summary.
    assert magoo.refresh(tmp_path, receipt).impact.rechecked == {"resolved": 2}
    assert receipt.details is None
    row.target = row.target.model_copy(update={"checkout_revision": "wrong"})
    call.return_value = CompletedProcess([], 0, row.model_dump_json())
    assert not magoo.refresh(tmp_path, receipt)


def test_refresh_spends_one_deadline_on_recent_reviews_and_keeps_saved_data(
    tmp_path, monkeypatch, receipt, row
):
    magoo._capture(receipt, row)
    attempts = {i: Mock(id=i, started=i, panel_key=None) for i in ("a", "b", "c")}
    panels = {i: receipt.model_copy(update={"run_id": n}) for n, i in enumerate(attempts, 1)}
    clock = Mock()
    clock.monotonic.side_effect = [100, 101, 119.75, 120]
    monkeypatch.setattr(outcomes, "time", clock)
    read = Mock(return_value=CompletedProcess([], 1, ""))
    monkeypatch.setattr(magoo, "_invoke", read)
    saved = attempts.copy()
    gaps = []
    outcomes._refresh_magoo(tmp_path, attempts, panels, gaps)
    assert [(c.args[2], c.kwargs["timeout"]) for c in read.call_args_list] == [
        ("3", 19),
        ("2", 0.25),
    ]
    assert attempts == saved
    assert "saved" in gaps[-1] and "20 seconds" in gaps[-1]


@pytest.mark.parametrize("metric,amount", [("reported_cost_usd", "0"), ("input_tokens", "800")])
def test_inconsistent_phase_total_does_not_replace_review(receipt, row, metric, amount):
    row.phases["reviewer"]["metrics"] = {
        **row.phases["reviewer"]["metrics"],
        metric: {**row.phases["reviewer"]["metrics"][metric], "amount": amount},
    }
    magoo._capture(receipt, row)
    assert receipt.sessions.reported_cost_usd == 0.0001
    assert receipt.details.phases == {}


@pytest.mark.parametrize("returned", [1, 2])
def test_only_unseen_calls_can_supply_a_missing_price(receipt, row, returned):
    # The full review has one priced call out of two. The reviewer has no prices.
    phase = row.phases["reviewer"]
    phase.update(returned=returned, outcomes={"succeeded": returned})
    phase["metrics"] = {
        "reported_cost_usd": dict(amount=None, reported=0, unit="USD"),
    }
    magoo._capture(receipt, row)
    assert receipt.sessions.reported_cost_usd == 0.0001
    assert bool(receipt.details.phases) == (returned == 1)


@pytest.mark.parametrize("missing", [False, True])
def test_only_compare_phase_metrics_with_matching_units(receipt, row, missing):
    metrics = dict(row.usage_summary_v1["metrics"])
    if missing:
        del metrics["input_tokens"]
    else:
        metrics["input_tokens"] = dict(amount="750", reported=2, unit="bytes")
    row.usage_summary_v1["metrics"] = metrics
    magoo._capture(receipt, row)
    assert "input_tokens" not in receipt.details.phases["reviewer"].metrics
    assert "input_tokens" in receipt.details.follow_up.metrics


def test_no_token_readings_is_distinct_from_an_omitted_metric(receipt, row):
    # Both calls reported input tokens in the original review.
    phase = row.phases["reviewer"]
    phase["metrics"] = {
        **phase["metrics"],
        "input_tokens": dict(amount=None, reported=0, unit="tokens"),
    }
    magoo._capture(receipt, row)
    assert not receipt.details.phases
    assert receipt.sessions.summary.metrics["input_tokens"].reported == 2

    del phase["metrics"]["input_tokens"]
    magoo._capture(receipt, row)
    assert "reviewer" in receipt.details.phases
