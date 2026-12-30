"""Plan a local brief or an existing issue using the actual Git and CLI handoff."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from crossby.ai_tools import AbstractAITool, InteractiveLaunchEvent, InteractiveLaunchEventKind
from crossby.models.ai import AIToolID, TokenUsage

from tests.integration import test_delivery
from tests.integration.delivery_project import PASS, PR, fake_writer, git
from tests.integration.test_delivery import SUBMIT, Host, invoke, response
from wade.models.plan_bundle import BUNDLE_MARKER
from wade.models.run import Finding, PlanRun
from wade.services import approval
from wade.services.approval import confirm_action
from wade.services.delivery import plan_input, plan_runtime, preparation, records, writer
from wade.services.delivery_preview import preview
from wade.utils.http import HTTPClient

host = test_delivery.host
PLAN = """# Bound retries

Add a cap and a regression test.

## Acceptance criteria
One retry per call.

## Complexity
medium
"""
CLEAN = PASS.model_copy(update={"docs": "not_applicable", "summary": "Complete plan."})
BLOCK = CLEAN.model_copy(
    update={
        "findings": (Finding(description="Specify rollback.", paths=("PLAN.md",), blocking=True),)
    }
)
FEATURE = ("implement", "42", "--recipe", "feature")


def saved(host: Host) -> PlanRun:
    (result,) = records.plans(host.root / ".git")
    return result


def file(host: Host, text: str = PLAN, name: str = "PLAN.md") -> str:
    source = host.root.parent / name
    source.write_text(text)
    return str(source)


def planner(host: Host, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    fake_writer(
        host.root,
        monkeypatch,
        f"""
case "$*" in
    --version*) echo '2.1.317 (Claude Code)' ;;
    *"--permission-mode plan"*)
        printf '%s' "$*" >> ../planning.log
        {command}
        ;;
    *)
        printf '%s' "$*" >> ../writing.log
        printf change > fix.py
        {SUBMIT} > ../answer ;;
esac
""",
    )


def test_inline_repair_continues_original_task_without_spending_code_round(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.review.side_effect = [response(BLOCK), response(CLEAN), response(PASS)]
    first = file(host)
    planner(host, monkeypatch, f'{SUBMIT} --plan - < "{first}"')
    out = invoke(*FEATURE)
    assert "Specify rollback" in out, out
    work = host.saved()
    job = saved(host)
    assert job.id == work.id and job.inline and job.checkout == work.checkout
    assert not job.accepted and not work.repairs and not host.mutations
    assert not (host.root.parent / "writing.log").exists()
    file(host, PLAN + "\n## Rollback\nRevert the cap.\n")
    out = invoke("resume", "42")
    assert "Ready for review" in out, out
    done = host.saved()
    plan = saved(host)
    assert plan.phase == "ready" and done.id == work.id and done.pr == PR
    assert done.preview.plan == plan.accepted["PLAN.md"]
    planning = (host.root.parent / "planning.log").read_text()
    writing = (host.root.parent / "writing.log").read_text()
    assert "Specify rollback" in planning and "Revert the cap" in writing
    assert planning.count("## Cleanup before handoff") == 2
    assert planning.index("# Plan cleanup") < planning.index("## Handoff")
    assert "# Implementation cleanup" not in planning and "# Plan cleanup" not in writing
    assert (
        writing.index("## Work")
        < writing.index("# Implementation cleanup")
        < writing.index("## Handoff")
    )
    assert "Revert the cap" in host.review.call_args.args[0].prompt
    assert [(a.stage, a.round, a.focused) for a in done.attempts] == [
        ("planner", 0, False),
        ("plan_review", 1, False),
        ("planner", 0, False),
        ("plan_review", 1, True),
        ("writer", 0, False),
        ("implementation_review", 1, False),
    ]
    host.prompt.assert_called_once()
    report = json.loads(invoke("stats", "--offline", "--json"))
    assert report["totals"]["samples"] == 1 and report["totals"]["attempts"] == 6
    sample = report["samples"][0]
    assert sample["planning"] == "new" and sample["had_plan"] is False
    plan_review = sample["reviews"][0]
    assert plan_review["rounds"] == plan_review["focused"] == 1
    assert plan_review["revised"] and plan_review["result"] == "clean"
    assert {c["stage"] for c in report["comparisons"] if c["dimension"] == "reviewer"} == {
        "plan_review",
        "implementation_review",
    }


def test_cleanup_methods_are_frozen_with_their_author_on_the_selected_base(host: Host) -> None:
    settings = test_delivery.CONFIG.replace(
        "methods: {writer:",
        "methods: {plan_cleanup: 'project:implement-test', "
        "implementation_cleanup: 'path:tidy', writer:",
    )
    (host.root / "tidy").mkdir()
    test_delivery.change_base(host, "tidy/SKILL.md", "Simplify the retry logic.")
    test_delivery.change_base(host, ".wade.yml", settings)
    (host.root / "tidy/SKILL.md").write_text("Unapproved cleanup.")
    out = invoke(*FEATURE, "--preview")
    assert out.index("Plan cleanup") < out.index("Plan review")
    assert out.index("Code cleanup") < out.index("Checks")
    assert "path:tidy" in out and "project:implement-test" in out
    run = preparation.propose(host.root, preview(host.root, "42", recipe="feature"))
    assert run.methods["plan_cleanup"] == "Use precise tests."
    assert run.methods["implementation_cleanup"] == "Simplify the retry logic."
    assert "Simplify the retry logic." in writer.instructions(run)
    assert "Unapproved cleanup." not in writer.instructions(run)
    # A run approved before the new method existed has no cleanup instructions.
    del run.methods["implementation_cleanup"]
    assert "## Cleanup before handoff" not in writer.instructions(run)
    direct = preparation.propose(host.root, preview(host.root, "42"))
    assert "plan_cleanup" not in direct.methods
    assert not host.review.called and not host.mutations


def test_explicit_handoff_reuses_the_accepted_plan_without_a_planner(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.review.side_effect = [response(CLEAN), response(PASS)]
    out = invoke("plan", "--issue", "42", "--from", file(host))
    assert "Plan cleanup" not in out
    job = saved(host)
    assert "reviewed" in out and job.accepted["PLAN.md"].reviewed
    assert not host.pull and "One retry per call" in host.review.call_args.args[0].prompt
    state = json.loads(invoke("plan", "--resume", job.id, "--json"))
    assert state["bundle"]["plans"][0]["markdown"] == PLAN
    assert "ticket" not in state and "methods" not in state
    assert "reviewed" in invoke("plan", "--resume", job.id)
    assert not json.loads(invoke("implement", "43", "--preview", "--json"))["plan"]
    request = json.loads(invoke(*FEATURE, "--preview", "--json"))
    assert request["recipe"]["planning"] == "reuse" and not request["recipe"]["planner"]
    preview = invoke(*FEATURE, "--preview")
    assert "Plan cleanup" not in preview and "Code cleanup" in preview
    planner(host, monkeypatch, "exit 22")
    out = invoke(*FEATURE)
    assert "Ready for review" in out, out
    assert not (host.root.parent / "planning.log").exists()
    assert "Add a cap" in (host.root.parent / "writing.log").read_text()
    assert host.review.call_count == 2
    samples = json.loads(invoke("stats", "--offline", "--json"))["samples"]
    assert [(s["kind"], s["had_plan"]) for s in samples] == [
        ("implementation", True),
        ("plan", True),
    ]


def test_terminal_close_preserves_checkout_and_never_scans_for_an_answer(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    filename = file(host)
    planner(host, monkeypatch, f'cp "{filename}" .wade/plans/native/PLAN.md')
    out = invoke("plan", "Improve retries")
    job = saved(host)
    assert "No plan submitted" in out and not job.bundle
    assert job.attempts[0].outcome == "cancelled"
    assert not host.review.called
    assert "one open plan" in invoke("submit", "--plan", filename, code=1)
    monkeypatch.chdir(job.checkout)
    assert "Plan received" in invoke("submit", "--plan", filename)
    monkeypatch.chdir(host.root)
    assert "reviewed" in invoke("plan", "--resume", job.id)
    assert saved(host).tasks[0].complexity == "medium"
    host.review.assert_called_once()
    assert not host.mutations


def test_new_brief_with_different_bases_and_dependencies(host: Host) -> None:
    first = file(host, PLAN.replace("medium", "easy"), "PLAN-copy.md")
    second = file(
        host,
        PLAN.replace("medium", "complex")
        + "\n## Depends On\n* `PLAN-copy.md`\n\n## Base Branch\ntrunk\n",
        "PLAN-migrate.md",
    )
    args = ("plan", "Roll out in steps", "--from", second, "--from", first)
    before = git(host.root, "worktree", "list", "--porcelain")
    assert "after PLAN-copy.md" in invoke(*args, "--preview")
    assert git(host.root, "worktree", "list", "--porcelain") == before
    assert not records.plans(host.root / ".git") and not host.prompt.called
    assert "reviewed" in invoke(*args)
    job = saved(host)
    assert not job.task and not job.accepted and not host.mutations
    assert [(t.base, t.complexity) for t in job.tasks] == [
        ("trunk", "complex"),
        ("integration", "easy"),
    ]
    request = host.review.call_args.args[0]
    assert all(
        s in request.prompt for s in ("Roll out in steps", "PLAN-copy.md", "PLAN-migrate.md")
    )
    host.review.assert_called_once()


@pytest.mark.parametrize(
    ("content", "error"),
    [
        (PLAN + "\n# Second heading\n", "exactly one"),
        (PLAN.replace("medium", "average"), "Complexity"),
        (PLAN + "\n## Base Branch\n../bad\n", "Base Branch"),
        (PLAN + "\n## Depends On\nPLAN-missing.md\n", "unknown"),
        (PLAN + "\n## Depends On\nPLAN-right.md\n", "cycle"),
    ],
)
def test_invalid_members_do_not_launch_or_spend_reviews(
    host: Host, content: str, error: str
) -> None:
    left = file(host, content, "PLAN-left.md")
    right = file(host, PLAN + "\n## Depends On\nPLAN-left.md\n", "PLAN-right.md")
    output = invoke("plan", "--from", left, "--from", right, code=1)
    assert error in output, output
    assert not records.plans(host.root / ".git") and not host.prompt.called
    assert not host.review.called and not host.pull


def test_repeated_proposal_preserves_blocker_and_material_edit_needs_new_round(host: Host) -> None:
    pointer = file(host)
    second = file(host, PLAN, "PLAN-b.md")
    host.review.side_effect = [response(BLOCK), response(CLEAN)]
    assert "Specify rollback" in invoke("plan", "--from", pointer, "--from", second)
    job = saved(host)
    again = ("plan", "--resume", job.id, "--from", pointer, "--from", second)
    assert "Specify rollback" in invoke(*again)
    assert host.review.call_count == 1
    file(host, PLAN + "\n## Risks\nConcurrent removal.\n", "PLAN-b.md")
    host.prompt.return_value = False
    assert "limit reached" in invoke(*again)
    assert host.review.call_count == 1 and saved(host).phase == "submitted"
    host.prompt.return_value = True
    with patch.object(plan_runtime, "generate", side_effect=AssertionError("Unexpected planner")):
        assert "reviewed" in invoke("plan", "--resume", job.id)
    assert [(a.round, a.focused) for a in saved(host).attempts] == [(1, False), (2, False)]


def test_changed_base_during_planning_uses_a_new_full_round(host: Host) -> None:
    host.review.side_effect = [response(BLOCK), response(CLEAN)]
    path = file(host)
    invoke("plan", "--issue", "42", "--from", path)
    original = saved(host)
    test_delivery.change_base(host, "other.txt", "Another task landed.")
    assert "reviewed" in invoke("plan", "--resume", original.id, "--from", path)
    updated = saved(host)
    assert updated.target.revision != original.target.revision
    assert (updated.checkout / "other.txt").read_text() == "Another task landed."
    assert "other.txt" in host.prompt.call_args_list[1].args[0]
    assert "one more" in host.prompt.call_args.args[0]
    assert [(a.round, a.focused) for a in updated.attempts] == [(1, False), (2, False)]
    assert updated.target.revision in host.review.call_args.args[0].prompt


def test_edited_checkout_is_preserved_without_acceptance(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    filename = file(host)
    planner(host, monkeypatch, f'touch accidental.py; {SUBMIT} --plan "{filename}"')
    assert "checkout changed" in invoke(*FEATURE)
    job = saved(host)
    assert (job.checkout / "accidental.py").is_file()
    assert not job.accepted and not host.review.called
    assert host.saved().phase == "parked" and not host.mutations


def test_accepted_scope_must_still_match_and_required_review_cannot_be_skipped(
    host: Host,
) -> None:
    test_delivery.change_base(
        host, ".wade.yml", test_delivery.CONFIG + "recipes:\n  defaults:\n    plan_review: false\n"
    )
    assert "review skipped" in invoke("plan", "--issue", "42", "--from", file(host))
    assert not host.review.called and not saved(host).accepted["PLAN.md"].reviewed
    assert "reuse accepted" in invoke(*FEATURE, "--preview")
    test_delivery.change_base(
        host,
        ".wade.yml",
        test_delivery.CONFIG.replace("project:\n", "project:\n  required_reviews: [plan_review]\n"),
    )
    assert "requires plan review" in invoke(*FEATURE, "--preview", code=1)
    assert "cannot skip" in invoke(*FEATURE, "--preview", "--use-brief", code=1)
    source = host.root / "ISSUES.md"
    source.write_text(source.read_text().replace("one retry", "two retries"))
    assert "requires plan review" in invoke(*FEATURE, "--preview", code=1)
    assert not host.mutations


def test_required_review_tracks_the_current_brief_before_launch(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery.change_base(
        host,
        ".wade.yml",
        test_delivery.CONFIG.replace("project:\n", "project:\n  required_reviews: [plan_review]\n"),
    )
    assert "reviewed" in invoke("plan", "--issue", "42", "--from", file(host))
    assert "reuse accepted" in invoke(*FEATURE, "--preview")
    tasks = host.root / "ISSUES.md"
    tasks.write_text(tasks.read_text().replace("one retry", "two retries"))
    fake_writer(host.root, monkeypatch, "echo fix > fix.py")
    assert "parked" in invoke(*FEATURE)
    run = host.saved()
    assert run.preview.plan and run.preview.plan.reviewed
    assert "two retries" in host.review.call_args.args[0].prompt
    assert host.review.call_count == 2 and not host.mutations


def test_plan_accepts_the_same_conversational_decision(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ("plan", "--issue", "42", "--from", file(host))
    monkeypatch.setattr(approval, "confirm_action", confirm_action)
    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    answer = invoke(*args, code=1).split("WADE_DECISION=")[1].split()[0]
    file(host, PLAN + "Additional acceptance criteria.\n")
    monkeypatch.setenv("WADE_DECISION", answer)
    assert "WADE_DECISION" in invoke(*args, code=1)
    file(host)
    monkeypatch.setenv("WADE_DECISION", answer)
    host.review.return_value = response(BLOCK)
    invoke(*args)
    host.review.assert_called_once()


def test_standalone_decline_and_changed_task_never_authorize_old_material(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ("plan", "--issue", "42", "--from", file(host))
    host.prompt.return_value = False
    assert "declined" in invoke(*args, code=1)
    assert not records.plans(host.root / ".git") and not host.review.called
    host.prompt.return_value = True
    host.review.return_value = response(BLOCK)
    invoke(*args)
    job = saved(host)
    again = ("plan", "--resume", job.id, "--from", file(host, PLAN + "Updated.\n"))
    source = host.root / "ISSUES.md"
    source.write_text(source.read_text().replace("one retry", "two retries"))
    host.prompt.return_value = False
    assert "left unchanged" in invoke(*again, code=1)
    assert "two retries" in host.prompt.call_args.args[0]
    host.review.assert_called_once()
    host.prompt.return_value = True
    host.review.return_value = response(CLEAN)
    assert "reviewed" in invoke(*again)
    assert "two retries" in saved(host).brief
    assert host.review.call_count == 2


@pytest.mark.parametrize("completed", [True, False])
def test_deferred_native_startup_delivers_prompt_once(
    host: Host, monkeypatch: pytest.MonkeyPatch, completed: bool
) -> None:
    test_delivery.change_base(
        host,
        ".wade.yml",
        test_delivery.CONFIG
        + "recipes:\n  defaults: {planner: codex, plan_review: {tool: claude}}\n",
    )
    monkeypatch.setattr(
        AbstractAITool, "detect_installed", lambda: [AIToolID.CLAUDE, AIToolID.CODEX]
    )
    session = Mock()

    def terminal(command: list[str], working_dir: Path, **kwargs: object) -> int:
        assert command[0] == "codex" and kwargs["prompt"] is None
        event = kwargs["on_event"]
        assert callable(event)
        for kind in ("plan_ready", "message_submitted" if completed else "plan_ready"):
            event(
                InteractiveLaunchEvent(
                    kind=InteractiveLaunchEventKind(kind), tool_id=AIToolID.CODEX
                ),
                session,
            )
        plan_input.submit(working_dir, plan_input.read([], stdin=PLAN))
        return 0

    with (
        patch("crossby.utils.versioning.detect_binary_version", return_value=(0, 154, 0)),
        patch("crossby.ai_tools.codex_terminal.run_terminal_plan", side_effect=terminal),
    ):
        out = invoke("plan", "Robust retries", code=0 if completed else 1)
    session.send_message.assert_called_once()
    assert "Robust retries" in session.send_message.call_args.args[0]
    assert ("reviewed" if completed else "twice") in out
    assert host.review.call_count == int(completed)


@pytest.mark.parametrize("split", [False, True])
def test_collected_plan_uses_the_same_validation_and_reports_usage(
    host: Host, monkeypatch: pytest.MonkeyPatch, split: bool
) -> None:
    native = AbstractAITool.get(AIToolID.CLAUDE)
    adapter = Mock()
    adapter.capabilities.return_value = Mock(
        plan_mode=native.capabilities().plan_mode, supports_plan_mode=False
    )
    answer = PLAN
    if split:
        second = PLAN.replace("Bound retries", "Report retries")
        second += "\n## Depends On\nPLAN-a.md\n\n## Base Branch\ntrunk\n"
        members = [
            {"filename": "PLAN-a.md", "markdown": PLAN},
            {"filename": "PLAN-b.md", "markdown": second},
        ]
        payload = json.dumps({"plans": members})
        answer = f"{BUNDLE_MARKER}\n```json\n{payload}\n```"
    adapter.run_plan_session.return_value = Mock(
        tool=AIToolID.CLAUDE, plan=answer, exit_code=0, usage=TokenUsage(input_tokens=122)
    )
    monkeypatch.setattr(AbstractAITool, "get", lambda _: adapter)
    monkeypatch.setattr(plan_runtime, "preflight_plan_session", Mock())
    assert "reviewed" in invoke("plan", "Robust retries")
    job = saved(host)
    prompt = adapter.run_plan_session.call_args.args[0].prompt
    assert prompt.index("# Plan cleanup") < prompt.index("## Handoff")
    assert "implementation_cleanup" not in job.methods
    assert job.bundle and job.bundle.plans[0].markdown == PLAN
    if split:
        assert BUNDLE_MARKER in adapter.run_plan_session.call_args.args[0].prompt.splitlines()
        assert job.tasks[1].base == "trunk" and job.tasks[1].depends_on == ("PLAN-a.md",)
    attempt = job.attempts[0]
    assert attempt.stage == "planner" and attempt.usage and attempt.usage.input_tokens == 122
    assert host.review.call_count == 1 and not host.mutations
    if split:
        assert "Published" in invoke("plan", "--resume", job.id, "--publish")
        accepted = saved(host).accepted
        assert accepted["PLAN-a.md"].base_branch == "integration"
        assert accepted["PLAN-b.md"].base_branch == "trunk"
        assert "Report retries" in (host.root / "ISSUES.md").read_text()
        host.review.assert_called_once()


def test_real_plan_fields_win_over_examples_and_heading_whitespace(host: Host) -> None:
    supplied = "\n\n# Example guide\n\n~~~md\n## Base Branch\nunknown\n"
    supplied += "## Depends On\nPLAN-other.md\n## Complexity\neasy\n~~~\n\n## Complexity\ncomplex\n"
    result = json.loads(invoke("plan", "--from", file(host, supplied), "--json"))
    assert result["brief"] == "Example guide"
    assert result["tasks"][0]["base"] == "integration"
    assert result["tasks"][0]["complexity"] == "complex"
    assert not result["tasks"][0]["depends_on"]
    assert "Repeated" in invoke(
        "plan", "--from", file(host, PLAN + "\n## Complexity\neasy\n"), code=1
    )


def test_unavailable_member_target_leaves_the_pending_handoff_resumable(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    planner(host, monkeypatch, "exit 0")
    invoke("plan", "Other branch")
    job = saved(host)
    source = file(host, PLAN + "\n## Base Branch\ntrunk\n")
    monkeypatch.chdir(job.checkout)
    invoke("submit", "--plan", source)
    monkeypatch.chdir(host.root)
    with patch.object(plan_input, "remote_target", side_effect=ValueError("offline")):
        assert "offline" in invoke("plan", "--resume", job.id, code=1)
    assert saved(host).ticket == job.ticket
    assert "reviewed" in invoke("plan", "--resume", job.id)
    assert saved(host).tasks[0].base == "trunk"
    host.review.assert_called_once()


def test_inline_moving_base_is_reviewed_and_delivered_on_the_same_branch(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.review.side_effect = [response(BLOCK), response(CLEAN), response(PASS)]
    filename = file(host)
    planner(host, monkeypatch, f'{SUBMIT} --plan "{filename}"')
    assert "Specify rollback" in invoke(*FEATURE)
    first = host.saved()
    test_delivery.change_base(host, "new.txt", "Added during review.")
    file(host, PLAN + "\n## Rollback\nRevert the cap.\n")
    out = invoke("resume", "42")
    assert "Ready for review" in out, out
    final = host.saved()
    assert final.id == first.id and final.branch == first.branch
    assert (final.checkout / "new.txt").read_text() == "Added during review."
    assert final.trusted and final.trusted.revision == saved(host).target.revision
    assert final.attempts[-1].base == saved(host).target.revision
    assert [(a.round, a.focused) for a in final.attempts if a.stage == "plan_review"] == [
        (1, False),
        (2, False),
    ]


def test_explicit_revision_replaces_a_pending_submission(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    planner(host, monkeypatch, "exit 0")
    invoke("plan", "Choose the final plan")
    job = saved(host)
    pending = job.common / ".wade/delivery/plan-input" / (job.ticket + ".json")
    monkeypatch.chdir(job.checkout)
    invoke("submit", "--plan", file(host, PLAN + "\nOld cap.\n"))
    assert pending.is_file()
    monkeypatch.chdir(host.root)
    revised = file(host, PLAN + "\nUse the final cap.\n")
    assert "reviewed" in invoke("plan", "--resume", job.id, "--from", revised)
    assert not pending.exists()
    prompt = host.review.call_args.args[0].prompt
    assert "Use the final cap" in prompt and "Old cap" not in prompt


def test_brief_keeps_a_verified_plan_target_only_for_the_same_tracker(host: Host) -> None:
    invoke("plan", "--issue", "42", "--base", "trunk", "--from", file(host))
    brief = (*FEATURE, "--preview", "--use-brief")
    result = json.loads(invoke(*brief, "--json"))
    assert result["plan"] is None and result["target"]["reason"] == "accepted plan"
    assert result["target"]["base"] == "trunk"
    assert "trunk" in invoke("plan", "--issue", "42", "--preview")
    assert (
        json.loads(invoke(*brief, "--base", "integration", "--json"))["target"]["base"]
        == "integration"
    )
    (host.root / "NEW.md").write_text((host.root / "ISSUES.md").read_text())
    test_delivery.change_base(
        host,
        ".wade.yml",
        test_delivery.CONFIG.replace("name: markdown", "name: markdown, settings: {path: NEW.md}"),
    )
    assert json.loads(invoke(*brief, "--json"))["target"]["reason"] == "project.base_branch"
    assert "project.base_branch" in invoke(*FEATURE, "--preview")
    assert "Planner" in invoke("plan", "--issue", "42", "--preview")
    assert "work from the brief" in invoke(*brief, "--base", "integration")


def test_clickup_reuses_one_verified_plan_by_alias_and_exact_native_id(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery.change_base(
        host,
        ".wade.yml",
        test_delivery.CONFIG.replace(
            "name: markdown", "name: clickup, settings: {team_id: team, list_id: payments}"
        ),
    )
    data = {
        "id": "001Ab/z",
        "custom_id": "PAY-142",
        "team_id": "team",
        "name": "Limit retries",
        "status": {"status": "Open"},
        "list": {"id": "payments"},
    }
    monkeypatch.setenv("CLICKUP_API_TOKEN", "fixture")
    monkeypatch.setattr(HTTPClient, "get", Mock(return_value=data))
    assert "reviewed" in invoke("plan", "--issue", "PAY-142", "--from", file(host))
    for name in ("PAY-142", "001Ab/z"):
        request = json.loads(invoke("implement", name, "--preview", "--json"))
        assert request["plan"]["task"]["task_id"] == "001Ab/z"
        assert request["recipe"]["planning"] == "reuse"
    data["id"] = "001ab/z"
    assert "different task" in invoke("implement", "PAY-142", "--preview", code=1)
    host.review.assert_called_once()


def test_contradictory_flags_fail_before_reading_a_plan(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plan_input, "read", lambda *_, **__: pytest.fail("Waited for a plan"))
    flags = ("--resume", "0" * 32, "--from", "-")
    assert "--publish-up-to" in invoke("plan", *flags, "--publish-up-to", "3", code=1)
    assert "Resume the saved target" in invoke("plan", *flags, "--base", "integration", code=1)


@pytest.mark.parametrize("text", ["x" * 2_000_001, "é" * 1_000_001])
def test_plan_stdin_rejects_excess_bytes(text: str) -> None:
    with pytest.raises(ValueError, match="2 MB"):
        plan_input.read([], stdin=text)


def test_inline_failure_after_fast_forward_does_not_offer_the_base_as_local_edits(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    planner(host, monkeypatch, "exit 0")
    assert "No plan submitted" in invoke(*FEATURE)
    test_delivery.change_base(host, "new.txt", "Other PR")
    planner(host, monkeypatch, "exit 1")
    assert "did not finish" in invoke("resume", "42")
    planner(host, monkeypatch, f'{SUBMIT} --plan "{file(host)}"')
    host.review.side_effect = [response(CLEAN), response(PASS)]
    assert "Ready for review" in invoke("resume", "42")
    start, refresh = host.prompt.call_args_list
    assert "Start feature" in start.args[0]
    assert "Planning inputs changed" in refresh.args[0] and "new.txt" in refresh.args[0]


def test_unresolved_new_plan_does_not_silently_select_an_old_proposal(host: Host) -> None:
    host.review.side_effect = [response(CLEAN), response(BLOCK)]
    args = ("plan", "--issue", "42", "--from")
    assert "reviewed" in invoke(*args, file(host))
    assert "Specify rollback" in invoke(*args, file(host, PLAN + "\nNew approach.\n"))
    latest, _ = records.plans(host.root / ".git")
    assert latest.id in invoke(*FEATURE, "--preview", code=1)
    assert not host.mutations
    assert "work from the brief" in invoke(*FEATURE, "--preview", "--use-brief")


def test_checkout_failure_cannot_replace_a_ready_plan(host: Host) -> None:
    invoke("plan", "--issue", "42", "--from", file(host))
    original = saved(host)
    edits = original.checkout / "uncommitted.md"
    edits.write_text("Local work.")
    revision = file(host, PLAN + "\nRevised.\n")
    assert "checkout changed" in invoke("plan", "--resume", original.id, "--from", revision, code=1)
    after = saved(host)
    assert after.bundle == original.bundle and after.accepted == original.accepted
    assert after.phase == "ready" and after.ticket == original.ticket
    assert edits.read_text() == "Local work."
    host.review.assert_called_once()


def test_single_plan_finding_can_cite_the_source_that_needs_a_change(host: Host) -> None:
    host.review.side_effect = [response(test_delivery.BLOCK), response(CLEAN)]
    invoke("plan", "--issue", "42", "--from", file(host))
    original = saved(host)
    revised = file(host, PLAN + "\n## Retry path\nCall retry() once in fix.py.\n")
    assert "reviewed" in invoke("plan", "--resume", original.id, "--from", revised)
    assert saved(host).attempts[-1].focused
    host.prompt.assert_called_once()


def test_resuming_a_writer_needs_no_finished_planner(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Freeze the approved recipe as it would appear just after accepting the inline plan.
    from wade.services.delivery import runtime
    from wade.services.delivery_preview import preview

    invoke("plan", "--issue", "42", "--from", file(host), "--recipe", "feature")
    accepted = saved(host).accepted["PLAN.md"]
    test_delivery.change_base(
        host, ".wade.yml", test_delivery.CONFIG + "recipes:\n  defaults: {planner: codex}\n"
    )
    request = preview(host.root, "42", recipe="feature", plan_requested=True)
    assert request.recipe.planner and request.recipe.planner.tool == AIToolID.CODEX
    monkeypatch.setattr(AbstractAITool, "detect_installed", lambda: [AIToolID.CLAUDE])
    runtime.preflight(request.model_copy(update={"plan": accepted}), host.root)


def test_first_run_respects_a_newly_approved_tracker(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.integration.test_delivery_preview import approve

    root = host.root
    invoke("plan", "--issue", "42", "--base", "trunk", "--from", file(host))
    git(root, "rm", "--cached", ".wade.yml")
    git(root, "commit", "-m", "Leave setup local")
    git(root, "push", "origin", "HEAD:refs/heads/integration")
    (root / "NEW.md").write_text((root / "ISSUES.md").read_text())
    (root / ".wade.yml").write_text(
        test_delivery.CONFIG.replace("name: markdown", "name: markdown, settings: {path: NEW.md}")
    )
    approve(root, monkeypatch)
    data = json.loads(invoke(*FEATURE, "--preview", "--json"))
    assert data["target"]["source"] == "local" and data["key"]["scope"].endswith("/NEW.md")
    assert data["plan"] is None


def test_cancelled_revision_keeps_the_last_blocker(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.review.return_value = response(BLOCK)
    planner(host, monkeypatch, "exit 0")
    assert "Specify rollback." in invoke("plan", "--issue", "42", "--from", file(host))
    again = ("plan", "--resume", saved(host).id)
    for _ in range(2):
        out = invoke(*again)
        assert out.count("No plan submitted") == 1 and out.count("Specify rollback.") == 1
    assert (host.root.parent / "planning.log").read_text().count("Specify rollback.") == 2
    host.review.assert_called_once()


def test_pending_handoff_takes_precedence_over_automatic_reuse(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    planner(host, monkeypatch, "exit 0")
    invoke("plan", "--issue", "42", "--from", file(host))
    invoke("plan", "--issue", "42")
    latest, _ = records.plans(host.root / ".git")
    assert "reuse" in invoke(*FEATURE, "--preview", "--json")
    monkeypatch.chdir(latest.checkout)
    invoke("submit", "--plan", file(host, PLAN + "\nUpdated approach.\n"))
    monkeypatch.chdir(host.root)
    assert latest.id in invoke(*FEATURE, "--preview", code=1)
    assert "reviewed" in invoke("plan", "--resume", latest.id)
    assert "Updated approach" in invoke(*FEATURE, "--preview", "--json")


def test_terminal_planning_rejects_unknown_effort_before_prompting(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery.change_base(
        host,
        ".wade.yml",
        test_delivery.CONFIG
        + "models: {claude: {medium: {effort: invalid}}}\n"
        + "recipes: {defaults: {plan_review: false}}\n",
    )
    planner(host, monkeypatch, "exit 1")
    assert "Unknown effort" in invoke("plan", "Improve retries", code=1)
    host.prompt.assert_not_called()
    assert not records.plans(host.root / ".git")


def test_detached_plan_retains_knowledge_feedback_with_original_identity(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery.change_base(
        host, ".wade.yml", test_delivery.CONFIG + "knowledge: {enabled: true}\n"
    )
    notes = "# Knowledge\n\n---\n\n## a1b2c3d4 | 2026-03-24 | plan\n\nSome content.\n\n---\n"
    test_delivery.change_base(host, "KNOWLEDGE.md", notes)
    planner(host, monkeypatch, "exit 0")
    assert "No plan submitted" in invoke("plan", "--issue", "42")
    job = saved(host)
    monkeypatch.chdir(job.checkout)
    invoke("knowledge", "feedback", "a1b2c3d4", "useful")
    owner = json.loads(invoke("knowledge", "proposals", "list"))["proposals"][0]["owner"]
    assert owner["operation_id"] == job.id
    assert owner["task_id"] == "42" and owner["base_commit"] == job.target.revision
    assert not (job.checkout / "KNOWLEDGE.ratings.jsonl").exists()
    assert not host.mutations
