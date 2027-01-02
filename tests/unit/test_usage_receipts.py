"""Cost scope, shared work and versioned panel evidence."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from crossby import api

from wade.models import comitia as native
from wade.models.continuity import TaskKey
from wade.models.outcomes import Sample
from wade.models.recipe import Participant
from wade.models.review_panel import panel_usage
from wade.models.run import Attempt
from wade.services import insights, outcomes, receipts, statistics
from wade.services.delivery import comitia, plan_runtime, runtime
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
    pending = next(line for line in groups.groups[0].lines if line.reported_usd is None)
    assert pending.session_usd == 2 and pending.tokens == {"input_tokens": 3}
    assert groups.groups[1].reported_usd is None
    assert groups.groups[2].bucket == "shared" and groups.groups[2].direct == 1
    assert insights.project(report, groups).unknown_direct == 1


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
    from wade.models.review_panel import panel_signals

    part = dict(returned=1, uncertain=0, reported=1, amount="0.38", unit="USD")
    info = dict(
        version=1,
        owner="magoo",
        run=1,
        revision=4,
        new_open=0,
        rechecked=2,
        resolved=1,
        still_open=1,
        unsuccessful=part,
        retries=part,
        body="SECRET",
    )
    signals = panel_signals(info, sessions)
    assert signals and "SECRET" not in signals.model_dump_json()
    for bad in (
        dict(info, revision=5),
        dict(info, resolved=2),
        dict(info, retries=dict(part, amount=3)),
    ):
        assert panel_signals(bad, sessions) is None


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
    read.return_value = answer.model_copy(update={"completed": ()})
    assert comitia._report(tmp_path, "comitia", checked, None).covers_task == (kind == "findings")
    for change in (
        {"outputs": {}},
        {"launch_key": "other"},
        {"approved_via": ""},
    ):
        read.return_value = answer.model_copy(update=change)
        with pytest.raises(DeliveryError):
            comitia._report(tmp_path, "comitia", checked, None)


@pytest.mark.parametrize("terminal", [True, False])
def test_failed_planner_collects_one_bound_session(tmp_path, monkeypatch, terminal):
    plan = SimpleNamespace(
        recipe=SimpleNamespace(planner=Participant(tool="claude")),
        attempts=[],
        id="example",
        checkout=tmp_path,
        common=tmp_path,
        root=tmp_path,
        target=SimpleNamespace(revision="base"),
        scope_digest="scope",
    )
    adapter = Mock(TOOL_ID="claude")
    adapter.launch.return_value = 1
    monkeypatch.setattr(plan_runtime.AbstractAITool, "get", lambda tool: adapter)
    monkeypatch.setattr(plan_runtime, "instructions", lambda p: "example")
    monkeypatch.setattr(plan_runtime.records, "save", Mock())
    monkeypatch.setattr(plan_runtime.jobs, "current", lambda: terminal)
    saved = Mock()
    monkeypatch.setattr(api, "record_usage_attempt", saved)
    usage = api.RunUsage(scope="session", source="native", reported_cost_usd=2, input_tokens=9)
    monkeypatch.setattr(
        api, "InteractiveUsage", lambda: SimpleNamespace(usage=usage), raising=False
    )

    def launch(*args):
        code = runtime.interactive(plan, adapter)
        if terminal:
            return code
        raise DeliveryError("failed")

    monkeypatch.setattr(plan_runtime, "converse", launch)
    monkeypatch.setattr(plan_runtime.terminal, "converse", launch)
    with pytest.raises(DeliveryError):
        plan_runtime.generate(plan)
    (attempt,) = plan.attempts
    assert attempt.outcome == "failed" and attempt.usage.input_tokens == 9
    assert saved.call_args.args[0].usage.scope == "session"
    assert statistics.price(outcomes._execution(attempt, None, False, {})) is None
    attempt.usage = None
    runtime.read_interactive(plan, attempt)
    assert attempt.usage is None


def test_delivery_comparison_excludes_partial_mixed_and_shared_work():
    now = datetime.now(UTC)
    records = []
    calls = {}
    for i in range(13):
        # A frozen panel can provide the basis even on older Crossby installations.
        sessions = panel_usage(
            dict(
                version=1,
                owner="magoo",
                segment="review",
                run=i + 1,
                revision=1,
                frozen=True,
                scope="invocation",
                source="owner",
                returned=2 if i == 10 else 1,
                uncertain=0,
                refused=0,
                basis="mixed" if i == 11 else "list",
                metrics={"reported_cost_usd": {"amount": str(i), "reported": 1, "unit": "USD"}},
            ),
            "magoo",
            i + 1,
        )
        a = outcomes._execution(
            Attempt(stage="pr_review", material="test", outcome="succeeded"), None, False, {}
        )
        calls[a.id] = a.model_copy(
            update={"source": "panel", "actor": "magoo/fast (claude/sonnet)", "sessions": sessions}
        )
        records.append(
            Sample(
                id=str(i),
                task=None,
                kind="implementation",
                recipe="quick",
                revision="1",
                complexity="medium",
                planning="skip",
                had_plan=False,
                phase="published",
                started=now,
                elapsed_seconds=i * 10,
                delivered=now,
                draft=False,
                interventions=0,
                repairs=0,
                attempts=(a.id,),
                reviews=(),
            )
        )
    records.append(records[-1].model_copy(update={"id": "duplicate"}))
    data = receipts.project(statistics.compare(records, calls, []), "task")
    (cohort,) = data.deliveries
    assert cohort.samples == 10 and cohort.median_usd == Decimal("4.5") and cohort.p90_usd == 8
    assert cohort.median_seconds == 45 and cohort.p90_seconds == 80
    assert data.excluded == {"shared": 2, "incomplete": 1, "unknown_or_mixed_basis": 1}
    assert data.reported_usd == sum(range(13))
    tasks = [
        s.model_copy(
            update={
                "task": TaskKey(provider="github", scope="private/path", task_id=s.id),
                "title": "Fix: retries" if i != 9 else "Add support",
                "recipe": "quick" if i < 5 else "thorough",
            }
        )
        for i, s in enumerate(records)
    ]
    report = statistics.compare(tasks, calls, [])
    view = insights.project(report, receipts.project(report, "task"))
    assert view.reported_usd == sum(range(13))
    assert view.breakdown.review_usd == view.reported_usd
    assert view.by_category["shared"].reported_usd == 12
    assert view.by_category["feature"].reported_usd == 9
    brief = insights.brief(view, None)
    assert brief["work_omitted"] > 0
    assert brief["breakdown"]["review_usd"] == str(sum(range(13)))
    assert len(view.forecasts) == 2
    fast, thorough = view.forecasts
    assert fast.samples == 5 and fast.category == "bugfix" and fast.median_usd == 2
    assert thorough.samples == 4 and thorough.median_gap_usd == Decimal("4.5")
    assert view.excluded["fewer_than_three_peers"] == 1
    assert view.excluded["shared_or_multiple_runs"] == 2
    assert "private/path" not in view.model_dump_json()
    assert insights.brief(view, "02")["work"] == []
    assert insights.brief(view, "2")["work"][0]["review_usd"] == "2"


@pytest.mark.parametrize("state", [None, "awaiting_report", "running", "starting", "waiting"])
def test_unavailable_launch_keeps_original_key_without_legacy_abandonment(
    tmp_path, monkeypatch, state
):
    receipt = native.ComitiaReview(
        version=2,
        integration_version=1,
        origin="wade-sample-review",
        launch_key="a" * 32,
        root=str(tmp_path.resolve()),
        plan_id="abcd",
        recipe="review",
        recipe_sha="b" * 64,
        status=state,
        approval="host",
        prior=None,
        format="independent",
        goal="review",
        declared={"report": "findings"},
        primary="report",
        refusals=[],
        require_blocked=["file_edits", "shell_writes"],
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
        material=[dict(path="proposal.md", sha256="c" * 64)],
    )
    attempt = Attempt(
        stage="plan_review",
        comitia=receipt,
        material="c" * 64,
        outcome="failed" if state else "running",
    )
    plan = SimpleNamespace(attempts=[attempt], checkout=tmp_path, id="sample")
    abandon = Mock(return_value=True)
    monkeypatch.setattr(comitia.approval, "confirm_action", abandon)
    monkeypatch.setattr(comitia, "executable", lambda: "comitia")
    lookup = Mock(side_effect=DeliveryError("temporarily unavailable"))
    monkeypatch.setattr(comitia, "_read", lookup)
    for _ in range(2):
        with pytest.raises(DeliveryError, match="temporarily unavailable"):
            comitia.recover(plan, "resume")
        assert receipt.status == state and attempt.outcome == "running"
        assert lookup.call_args.args[-3:] == ("integration", "--launch-key", "a" * 32)
    abandon.assert_not_called()


@pytest.mark.parametrize("exit_code", [0, 1])
def test_complete_bound_report_survives_launcher_exit(tmp_path, monkeypatch, exit_code):
    plan = SimpleNamespace(
        id="example",
        checkout=tmp_path,
        root=tmp_path,
        attempts=[],
        target=SimpleNamespace(revision="base"),
        explanation="",
    )
    monkeypatch.setattr(comitia.approval, "can_confirm", lambda: True)
    monkeypatch.setattr(comitia, "executable", lambda: "comitia")
    monkeypatch.setattr(comitia.records, "save", Mock())
    monkeypatch.setattr(comitia.requirements, "plan_scope", lambda p: "scope")
    monkeypatch.setattr(comitia.jobs, "current", lambda: None)
    launched = Mock(return_value=SimpleNamespace(returncode=exit_code))
    monkeypatch.setattr(comitia.subprocess, "run", launched)
    binding = {}

    def read(root, binary, schema, cmd, *args):
        if cmd == "check":
            options = dict(zip(args[1::2], args[2::2], strict=True))
            binding.update(
                integration_version=1,
                origin=options.get("--origin"),
                launch_key=options.get("--launch-key"),
                root=str(root),
                plan_id="abcd",
                recipe=args[0],
                recipe_sha="b" * 64,
                approval="host",
                prior=None,
                format="independent",
                goal=options["--goal"],
                declared={"report": "findings"},
                primary="report",
                material=[
                    dict(path=options["--material"], sha256=hashlib.sha256(b"bundle").hexdigest())
                ],
            )
            return schema(
                **binding,
                version=2,
                refusals=[],
                require_blocked=["file_edits", "shell_writes"],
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
        assert cmd == "integration" and args == (
            "--launch-key",
            plan.attempts[0].comitia.launch_key,
        )
        return schema(
            **binding,
            status="done",
            approved_via="terminal",
            run=1,
            completed=["reader"],
            outputs={"report": dict(type="findings", status="available", value=[])},
            failures=[],
            disagreements=[],
        )

    monkeypatch.setattr(comitia, "_read", read)
    result = comitia._run(plan, "review", "bundle", head="revision")
    (attempt,) = plan.attempts
    assert result.covers_task and attempt.assessment == result
    assert attempt.outcome == "succeeded" and attempt.comitia.run_id == 1
    comitia.recover(plan, "resume")
    launched.assert_called_once()


def test_review_material_uses_patch_bytes_and_prompt(tmp_path):
    def key(folder, change, task="check"):
        folder.mkdir(exist_ok=True)
        diff = folder / "candidate.diff"
        diff.write_bytes(change)
        return runtime._material(f"{task} {diff}", (diff,))

    original = key(tmp_path / "one", b"change")
    assert key(tmp_path / "two", b"change") == original
    assert key(tmp_path / "two", b"changed") != original
    assert key(tmp_path / "two", b"change", "new") != original


def test_local_snapshot_requires_verified_call_and_preserves_unknowns(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / ".wade" / "usage-estimates.json"
    path.parent.mkdir(exist_ok=True)
    writer = Participant(tool="claude")
    item = Attempt(stage="writer", participant=writer, material="private", outcome="succeeded")
    shared = api.UsageAttempt(
        app="wade",
        project=tmp_path,
        attempt_id=item.id,
        workflow="wade.writer",
        tool="claude",
        started_at=item.started,
        finished_at=datetime.now(UTC),
        outcome="succeeded",
    )
    call = outcomes._execution(item, shared, False, {})
    entry = dict(
        attempt_id=item.id,
        app="wade",
        workflow="wade.writer",
        tool="claude",
        model=None,
        started_at=item.started.isoformat(),
        estimated_usd="0.72",
        method="plan_tokens",
        samples=7,
    )
    snapshot = dict(
        version=1,
        generated_at=item.started.isoformat(),
        estimates=[entry],
        estimation_skipped_records=0,
    )
    path.write_text(json.dumps(snapshot))

    def view(a):
        data = statistics.compare([], {a.id: a}, [])
        return insights.project(data, receipts.project(data, "task"))

    good = view(call)
    assert good.estimated_usd == Decimal("0.72") and good.reported_usd is None
    assert good.unknown_direct == 0 and item.id not in good.model_dump_json()
    assert good.cost_sources == {"calculated_unknown": Decimal("0.72")}
    for source in ("public", "manual"):
        tagged = dict(entry, price_source=source, cost_source="calculated", fee_usd="1234.56")
        path.write_text(json.dumps(dict(snapshot, estimates=[tagged])))
        report = view(call)
        expected = {"calculated_" + source: Decimal("0.72")}
        assert report.cost_sources == report.breakdown.cost_sources == expected
        assert report.work[0].cost_sources == report.work[0].drivers[0].cost_sources == expected
        context = json.dumps(insights.brief(report, None))
        assert "calculated_" + source in context and "1234.56" not in context
        assert item.id not in context
    assert view(outcomes._execution(item, None, False, {})).estimated_usd is None
    paid = call.model_copy(
        update={"usage": api.RunUsage(source="test", scope="invocation", reported_cost_usd=0)}
    )
    assert view(paid).reported_usd == 0 and view(paid).estimated_usd is None
    assert view(paid).cost_sources == {"provider": Decimal(0)}
    for rows in ([entry, entry], [dict(entry, model="other")], [dict(entry, estimated_usd=-2)]):
        path.write_text(json.dumps(dict(snapshot, estimates=rows)))
        assert view(call).estimated_usd is None and view(call).unknown_direct == 1


def test_crossby_export_keeps_sources_and_owner_totals_separate(tmp_path, monkeypatch):
    """Exercise the installed producer's CLI with synthetic local records."""
    import json
    import subprocess
    import sys

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    start = datetime(2026, 12, 4, tzinfo=UTC)
    data = {}
    owners = []
    for app, tool, cost in (
        ("wade", "codex", None),
        ("wade", "grok", None),
        ("wade", "claude", 0.125),
        ("magoo", "codex", None),
        ("comitia", "grok", None),
    ):
        item = Attempt(
            stage="writer",
            participant=Participant(tool=tool),
            material="private",
            started=start,
            outcome="succeeded",
        )
        record = api.UsageAttempt(
            app=app,
            project=tmp_path,
            attempt_id=item.id,
            workflow=app + ".writer",
            tool=tool,
            started_at=start,
            finished_at=start,
            outcome="succeeded",
            usage=api.RunUsage(
                scope="invocation",
                source="native",
                reported_cost_usd=cost,
                input_tokens=100,
                output_tokens=10,
            ),
        )
        assert api.record_usage_attempt(record)
        if app == "wade":
            data[item.id] = outcomes._execution(item, record, False, {})
        else:
            owners.append(record)
    period = dict(start="2026-12-01", end="2027-01-01", used_percent=50)
    plans = tmp_path / "plans.json"
    plans.write_text(
        json.dumps(
            [
                dict(period, tool="codex", plan="Plus"),
                dict(period, tool="grok", plan="Plus", fee_usd=12),
            ]
        )
    )
    snapshot = tmp_path / ".wade" / "usage-estimates.json"
    snapshot.parent.mkdir(exist_ok=True)
    executable = Path(sys.executable).with_name(
        "crossby.exe" if sys.platform == "win32" else "crossby"
    )
    snapshot.write_bytes(
        subprocess.check_output(
            [
                str(executable),
                "stats",
                "--all-projects",
                "--insights",
                "--plans",
                str(plans),
                "--include-tests",
                "--estimate-members",
                "--json",
            ],
            cwd=tmp_path,
        )
    )
    stats = statistics.compare([], data, []).model_copy(update={"owner_calls": tuple(owners)})
    view = insights.project(stats, receipts.project(stats, "task"))
    assert view.cost_sources == {
        "provider": Decimal("0.125"),
        "calculated_public": 5,
        "calculated_manual": 3,
    }
    assert view.estimated_usd == 8
    assert {r.app: r.cost_sources for r in view.owner_usage} == {
        "magoo": {"calculated_public": 5},
        "comitia": {"calculated_manual": 3},
    }
    brief = json.dumps(insights.brief(view, None))
    assert all(name not in brief for name in ("price_url", "fee_usd", "plan_source", *data))


def test_automatic_backfill_and_coverage_refresh_offline(tmp_path, monkeypatch):
    import json

    for variable in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "LOCALAPPDATA"):
        monkeypatch.setenv(variable, str(tmp_path))
    project = Path(tmp_path.anchor) / "pricing-examples"
    at = datetime(2026, 12, 1, tzinfo=UTC)
    data = {}
    for i, cost in enumerate([None, 0, None]):
        model = "gpt-6.2-sol" if i < 2 else None
        item = Attempt(
            stage="writer",
            participant=Participant(tool="codex", model=model),
            material="secret",
            started=at,
            outcome="succeeded",
        )
        row = api.UsageAttempt(
            app="wade",
            project=project,
            attempt_id=item.id,
            workflow="wade.writer",
            tool="codex",
            model=model,
            started_at=at,
            finished_at=at,
            outcome="succeeded",
            usage=api.RunUsage(
                scope="invocation",
                source="codex result",
                reported_cost_usd=cost,
                input_tokens=1000000,
                output_tokens=0,
            ),
        )
        assert api.record_usage_attempt(row)
        data[item.id] = outcomes._execution(item, row, False, {})
    stats = statistics.compare([], data, [])

    def report():
        return insights.project(stats, receipts.project(stats, "task"))

    first = report()
    assert first.snapshot_at is None
    assert first.coverage.counts == {"provider": 1, "calculated": 1, "unknown": 1}
    assert first.coverage.percentages["calculated"] == 33.3
    assert first.coverage.confidence["modeled"] == 1
    assert first.cost_sources == {"provider": 0, "calculated_api": 2}
    assert first.reported_usd == 0 and first.estimated_usd == 2
    assert first.work[0].coverage == first.breakdown.coverage == first.coverage
    cfg = tmp_path / "crossby" / "pricing.json"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(json.dumps({"rates": {"gpt-6.2-sol": {"input": 7, "output": 0, "cached": 0}}}))
    second = report()
    assert second.cost_sources == {"provider": 0, "calculated_manual_api": 7}
    context = json.dumps(insights.brief(second, None))
    assert "calculated_manual_api" in context and "coverage" in context
    assert all(
        key not in context for key in ("price_url", "rate_model", "fee_usd", "secret", *data)
    )
    cfg.write_text("{invalid")
    partial = report()
    assert partial.estimated_usd is None and partial.coverage.counts["unknown"] == 2
    assert any("automatic estimates unavailable" in msg for msg in partial.gaps)
