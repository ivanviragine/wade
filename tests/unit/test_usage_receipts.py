"""Cost scope, shared work and versioned panel evidence."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby import api

from wade.models import comitia as native
from wade.models.continuity import TaskKey
from wade.models.outcomes import Sample
from wade.models.recipe import Participant
from wade.models.review_panel import panel_usage
from wade.models.run import Attempt
from wade.services import outcomes, receipts, statistics
from wade.services.delivery import comitia
from wade.services.delivery.records import DeliveryError


def test_session_never_supplies_invocation_and_shared_attempt_counts_once(tmp_path):
    writer = Participant(tool="claude")
    item = Attempt(
        stage="writer",
        participant=writer,
        material="foo",
        outcome="succeeded",
        usage=api.RunUsage(source="native", scope="session", reported_cost_usd=2),
    )
    shared = api.UsageAttempt(
        app="wade",
        project=tmp_path,
        attempt_id=item.id,
        workflow="wade.writer",
        tool="claude",
        started_at=item.started,
        finished_at=datetime.now(UTC),
        outcome="succeeded",
        usage=api.RunUsage(source="native", scope="invocation", input_tokens=3),
    )
    call = outcomes._execution(item, shared, False, {})
    assert statistics.price(call) is None
    session = outcomes._execution(item, None, False, {})
    assert statistics.price(session) is None
    assert call.usage.input_tokens == 3 and call.usage.reported_cost_usd is None
    paid = call.model_copy(
        update={
            "id": "paid",
            "usage": api.RunUsage(scope="invocation", source="test", reported_cost_usd=0.18),
        }
    )
    zero = call.model_copy(
        update={
            "id": "free",
            "usage": api.RunUsage(scope="invocation", source="test", reported_cost_usd=0),
        }
    )

    def sample(task, keys):
        return Sample(
            id=task,
            task=TaskKey(provider="github", scope="repo", task_id=task),
            kind="implementation",
            recipe="quick",
            revision="1",
            complexity=None,
            planning="skip",
            had_plan=False,
            phase="done",
            started=None,
            elapsed_seconds=None,
            interventions=0,
            repairs=0,
            attempts=keys,
            reviews=(),
        )

    records = [sample("01", (item.id, "paid", "free")), sample("1", ("paid",))]
    report = statistics.compare(records, {a.id: a for a in (call, paid, zero)}, [])
    assert report.totals.reported_usd == 0.18 and report.totals.missing_cost == 1
    groups = receipts.project(report, "task")
    assert groups.reported_usd == Decimal(".18")
    assert groups.groups[0].reported_usd == 0
    assert groups.groups[1].reported_usd is None
    assert groups.groups[2].bucket == "shared" and groups.groups[2].direct == 1


def test_single_tool_does_not_prove_panel_coverage():
    summary = dict(
        version=1,
        owner="magoo",
        segment="review",
        run=1,
        revision=4,
        frozen=True,
        scope="invocation",
        source="owner",
        returned=2,
        uncertain=0,
        refused=0,
        basis=None,
        metrics={"reported_cost_usd": {"amount": "0.38", "reported": 1, "unit": "USD"}},
    )
    sessions = panel_usage(summary, "magoo", 1)
    assert sessions.reported_cost_usd == 0.38 and not sessions.fully_priced
    assert panel_usage(summary, "magoo", 2) is None
    assert panel_usage(dict(summary, frozen=False), "magoo", 1) is None


@pytest.mark.parametrize("kind", ["decision", "findings"])
def test_native_named_outputs_and_coverage(tmp_path: Path, monkeypatch, kind):
    common = dict(
        integration_version=1,
        plan_id="abcd",
        launch_key="a" * 32,
        recipe_sha="b" * 64,
        root=str(tmp_path.resolve()),
        origin="proposal",
        recipe="review",
        primary="result",
        declared={"result": kind},
        material=[{"path": "plan.md", "sha256": "a" * 64}],
        approval="host",
        prior=None,
        goal="review",
        format="independent",
    )
    checked = native.ComitiaReview(
        **common,
        version=2,
        require_blocked=["file_edits", "shell_writes"],
        refusals=[],
        seats=[
            dict(
                id="reader",
                role="participant",
                tool="claude",
                model=None,
                effort=None,
                commands=False,
            )
        ],
    )
    comitia._verify_contract(checked, "proposal", "a" * 32, review=kind == "findings")
    with pytest.raises(DeliveryError):
        comitia._verify_contract(checked, "proposal", "a" * 32, review=kind != "findings")
    answer = native.LinkedReport(
        **common,
        approved_via="terminal",
        status="done",
        run=3,
        completed=["reader"],
        outputs={
            "result": {
                "type": kind,
                "status": "available",
                "value": [] if kind == "findings" else "Choice A",
            }
        },
        failures=[],
        disagreements=[],
    )
    read = Mock(return_value=answer)
    monkeypatch.setattr(comitia, "_read", read)
    assessment = comitia._report(tmp_path, "comitia", checked, None)
    assert assessment.covers_task == (kind == "findings")
    assert checked.advice == ("Choice A" if kind == "decision" else None)
    assert checked.sessions is None
    for change in (
        {"completed": ()},
        {"outputs": {}},
        {"launch_key": "other"},
        {"approved_via": ""},
    ):
        read.return_value = answer.model_copy(update=change)
        with pytest.raises(DeliveryError):
            comitia._report(tmp_path, "comitia", checked, None)
