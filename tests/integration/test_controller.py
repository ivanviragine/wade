"""Managed delivery with a real Git remote, disposable writer and no live model calls."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.models.ai import AIToolID
from typer.testing import CliRunner

from tests.integration.delivery_project import PASS, PR, TASKS, fake_writer, git, make_project
from wade.cli.main import app
from wade.git import candidate
from wade.git.repo import GitError
from wade.models.recipe import ReviewChoice
from wade.models.run import Assessment, Attempt, Authorization, Reply, Run
from wade.models.task import Task, TaskState
from wade.services import approval, delivery_preview
from wade.services.delivery import (
    controller,
    flow,
    handoff,
    plan_runtime,
    preparation,
    records,
    runtime,
    writer,
)
from wade.services.delivery.records import DeliveryError
from wade.services.delivery_preview import preview, scope_digest


@pytest.fixture
def project(tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return make_project(tmp_git_repo, monkeypatch)


@pytest.fixture
def run(project: Path) -> Run:
    return preparation.propose(project, preview(project, "42"))


def ready(run: Run) -> None:
    assert records.claim(run) is run
    preparation.prepare(run)
    run.phase = "writing"
    run.fingerprint = candidate.fingerprint(run)
    records.save(run)


def test_real_writer_and_cli_roundtrip(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    cmd = shlex.join([sys.executable, "-I", "-m", "wade", "submit", "--json"])
    fake_writer(
        run.root,
        monkeypatch,
        f"""
printf '%s' "$*" > ../launch
printf first > fix.py
{cmd} > ../first
{cmd} > ../duplicate
printf repaired > fix.py
{cmd} > ../second
""",
    )
    prompt = Mock(return_value=True)
    monkeypatch.setattr(approval, "confirm_action", prompt)
    calls = []

    def complete(current: Run) -> Reply:
        assert current.phase == "closing"
        assert current.writer and current.submission
        calls.append(current.submission.ticket)
        if len(calls) == 1:
            current.repairs += 1
            return Reply(kind="repair", message="Cover retry count.")
        assert (current.checkout / "fix.py").read_text() == "repaired"
        return Reply(kind="published", message="Delivered")

    result = controller.start(run.root, run.preview, complete, continuation="wade implement 42")
    assert result.kind == "published"
    assert len(set(calls)) == len(calls) == 2
    prompt.assert_called_once()
    parent = run.root.parent
    assert (parent / "first").read_bytes() == (parent / "duplicate").read_bytes()
    assert Reply.model_validate_json((parent / "second").read_bytes()) == result
    command = (parent / "launch").read_text()
    assert "Use precise tests." in command and "Unapproved method" not in command
    assert "Duplicate retries" in command and "wade submit" in command
    assert "--dangerously-skip" not in command and "--allowedTools" not in command
    saved = controller.select(run.root, task_id="42")
    assert saved and not records.busy(saved) and saved.repairs == 1
    assert saved.attempts[0].stage == "writer" and saved.attempts[0].outcome == "succeeded"
    assert saved.approvals[0].action == "launch"
    assert saved.start == git(run.root, "rev-parse", "HEAD")
    assert (parent / "setup.log").read_text() == "once\n"
    assert (run.root / ".agents/skills/implement-test/SKILL.md").read_text() == "Unapproved method."
    assert not (run.root / "fix.py").exists()
    assert not list((run.checkout / ".wade/handoff").glob("*.json"))


def test_approval_and_schema_unavailable_leave_no_run(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(approval.NeedsTerminalError, match="wade implement 42"):
        controller.start(
            run.root, run.preview, Mock(), continuation="wade implement 42 --recipe quick-fix"
        )
    prompt = Mock(return_value=False)
    monkeypatch.setattr(approval, "confirm_action", prompt)
    assert controller.start(run.root, run.preview, Mock(), continuation="test").kind == "parked"
    prompt.assert_called_once()
    monkeypatch.setattr(api, "preflight", Mock(side_effect=api.AskError("No JSON support")))
    with pytest.raises(DeliveryError, match="Change reviewer"):
        controller.start(run.root, run.preview, Mock(), continuation="test")
    prompt.assert_called_once()
    assert not records.history(run.common) and not run.checkout.exists()
    assert not (run.root.parent / "setup.log").exists()
    assert CliRunner().invoke(app, ["submit", "--yes"]).exit_code != 0


def test_timeout_and_terminal_answer_return_to_same_controller(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready(run)
    (run.checkout / "test.py").write_text("assert True\n")
    assert handoff.submit(run.checkout, wait=0).kind == "progress"
    assert handoff.submit(run.checkout, wait=0).kind == "progress"
    question = Authorization(action="extend", evidence="abc", description="Extend one round?")
    pending = Reply(kind="decision", message="wade resume 42", question=question)
    advance = Mock(side_effect=[pending, Reply(kind="published", message="ok")])
    controller._step(run, advance)
    assert handoff.submit(run.checkout) == pending
    with monkeypatch.context() as outside:
        outside.chdir(run.root.parent)
        outside.setattr(approval, "can_confirm", lambda: False)
        preview = flow.resume(run)
        assert preview.question == question
        assert shlex.join(["wade", "resume", "42", "--repo", str(run.checkout)]) in preview.message
    controller._step(run, advance)
    advance.assert_called_once()
    with pytest.raises(approval.NeedsTerminalError, match="wade resume 42"):
        controller.resume(run, advance)
    assert not run.approvals
    monkeypatch.setattr(approval, "confirm_action", lambda *args: True)
    assert controller.resume(run, advance).kind == "progress"
    assert records.load(run.common, run.id).controller == os.getpid()
    controller._step(run, advance)
    assert run.approvals == [question]
    assert handoff.submit(run.checkout).kind == "published"
    assert run.repairs == 0 and not run.attempts and advance.call_count == 2
    assert CliRunner().invoke(app, ["submit"]).exit_code == 1  # main checkout


def test_closed_writer_changed_content_and_relabel(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(run.root, monkeypatch, "printf first > fix.py\n")
    monkeypatch.setattr(approval, "confirm_action", lambda *args: True)
    advance = Mock(side_effect=AssertionError("No submission"))
    result = controller.start(run.root, run.preview, advance, continuation="wade implement 42")
    assert result.kind == "parked"
    saved = controller.select(run.root, task_id="42")
    assert saved and saved.phase == "parked"
    (run.root / "ISSUES.md").write_text(TASKS.replace("complexity:easy", "complexity:complex"))
    assert preview(run.root, "42").recipe.name == "rigorous"
    edit = saved.checkout / "fix.py"
    edit.write_text("later")
    prompt = Mock(side_effect=[False, True])
    monkeypatch.setattr(approval, "confirm_action", prompt)
    assert controller.resume(saved, advance).kind == "parked"
    assert "fix.py" in prompt.call_args.args[0] and edit.read_text() == "later"
    fake_writer(run.root, monkeypatch, "exit 0\n")
    assert controller.resume(saved, advance).kind == "parked"
    assert controller.resume(saved, advance).kind == "parked"
    assert prompt.call_count == 2
    updated = records.load(saved.common, saved.id)
    assert updated.preview.recipe.name == "quick-fix" and edit.read_text() == "later"
    assert [a.action for a in updated.approvals] == ["launch", "include"]
    assert (run.root.parent / "setup.log").read_text() == "once\n"
    assert updated.repairs == 0 and len(updated.attempts) == 3


def test_parallel_tasks_share_a_base_but_never_a_writer(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready(run)
    same = preparation.propose(run.root, run.preview)
    assert records.claim(same).id == run.id
    assert controller.start(run.root, run.preview, Mock(), continuation="test").kind == "progress"
    second = preparation.propose(run.root, preview(run.root, "43"))
    ready(second)
    assert second.start == run.start and second.checkout != run.checkout
    assert len(records.history(run.common)) == 2
    with pytest.raises(DeliveryError, match="Several"):
        controller.select(run.root)
    run.pr = PR
    records.save(run)
    monkeypatch.setattr(controller, "origin_repository", lambda _: PR.repository)
    by_pr = controller.select(run.root, pr=107)
    assert by_pr and by_pr == controller.select(run.root, task_id="42")
    assert not controller.select(run.root, task_id="107")
    with pytest.raises(DeliveryError, match="not both"):
        controller.select(run.root, task_id="42", pr=107)
    assert controller.select(second.checkout) == second
    assert controller.resume(run, Mock()).kind == "progress"
    run.controller, run.writer = None, os.getpid()
    records.save(run)
    with pytest.raises(DeliveryError, match="still be running"):
        controller.resume(run, Mock())


def test_pr_allowance_survives_new_recipe_and_duplicate_request(project: Path) -> None:
    choice = ReviewChoice(runner="github", max_rounds=1, bots=("codex",))
    assert records.pr_budget(PR, choice).limit == 1
    spent = records.pr_budget(PR, choice, spend_on="first")
    assert spent.heads == ("first",)
    with pytest.raises(DeliveryError, match="already"):
        records.pr_budget(PR, choice, spend_on="first")
    with pytest.raises(DeliveryError, match="recipients"):
        records.pr_budget(PR, choice.model_copy(update={"bots": ("new",)}), spend_on="next")
    with pytest.raises(DeliveryError, match="No PR review rounds"):
        records.pr_budget(PR, choice.model_copy(update={"max_rounds": 5}), spend_on="next")
    assert records.pr_budget(PR, None) == spent
    assert not records.pr_budget(PR.model_copy(update={"number": 108}), choice).heads


def test_scope_and_eligibility_recheck(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    task = run.preview.task
    downstream = (
        "\n\n<!-- wade:deps:start -->\n## Dependencies\n\n**Blocks:** #43\n<!-- wade:deps:end -->"
    )
    assert scope_digest(task.model_copy(update={"body": task.body + downstream})) == scope_digest(
        task
    )
    prerequisite = downstream.replace("Blocks", "Depends on")
    updated = task.model_copy(update={"body": task.body + prerequisite})
    assert scope_digest(updated) != scope_digest(task)
    assert scope_digest(
        task.model_copy(update={"body": task.body + "\n\n**Blocks:** first required step"})
    ) != scope_digest(task)
    target = run.preview.target
    other = Task(id="43", title="Other")
    read = Mock(
        side_effect=[
            updated,
            other,
            updated,
            other.model_copy(update={"state": TaskState.CLOSED}),
            task.model_copy(update={"state": TaskState.CLOSED}),
        ]
    )
    monkeypatch.setattr(delivery_preview, "read_task", read)
    assert preparation.current_task(run, target) == updated
    assert "Prerequisite 43" in run.preview.warnings[0]
    with pytest.raises(DeliveryError, match="requirements changed"):
        preparation.check_scope(run, target)
    assert not run.preview.warnings
    assert preparation.current_task(run, target).state == TaskState.CLOSED
    assert "is closed" in run.preview.warnings[0]


def test_base_moves_during_launch_approval(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    def approve(*args: str) -> bool:
        git(run.root, "commit", "--allow-empty", "-m", "Another delivery")
        git(run.root, "push", "origin", "HEAD:integration")
        return True

    monkeypatch.setattr(approval, "confirm_action", approve)
    previous = run.start
    assert preparation.authorize(run, "test")
    assert run.start == run.preview.target.revision != previous
    assert not run.checkout.exists() and not records.history(run.common)


@pytest.mark.parametrize("accept", [True, False])
def test_file_changes_at_launch_can_be_accepted_here(
    run: Run, monkeypatch: pytest.MonkeyPatch, accept: bool
) -> None:
    previous = run.start

    def approve(question: str, *args: str) -> bool:
        if "Work changed" in question:
            assert "added.txt" in question
            return accept
        (run.root / "added.txt").write_text("new work")
        git(run.root, "add", "added.txt")
        git(run.root, "commit", "-m", "Edit during launch")
        git(run.root, "push", "origin", "HEAD:integration")
        return True

    monkeypatch.setattr(approval, "confirm_action", approve)
    assert preparation.authorize(run, "test") is accept
    assert (run.start != previous) is accept


def test_checkout_replaced_during_status_cannot_inherit_ownership(run: Run) -> None:
    candidate.prepare(run)
    root = run.checkout
    # A clean filter runs inside Git's status read. Replace the worktree
    # pointer with an identical copy while keeping the branch and HEAD.
    (root / ".gitattributes").write_text("ISSUES.md filter=swap\n")
    git(root, "config", "filter.swap.clean", "cp .git .git-next && mv .git-next .git && cat")
    (root / "ISSUES.md").write_text(TASKS.replace("one retry", "two tries"))
    with pytest.raises(GitError, match="worktree or branch changed"):
        candidate.inspect(run)


def test_existing_checkout_or_branch_and_switched_origin(run: Run) -> None:
    run.checkout.mkdir()
    marker = run.checkout / "keep"
    marker.write_text("mine")
    with pytest.raises(GitError, match="already exists"):
        candidate.prepare(run)
    assert marker.read_text() == "mine"
    run.checkout = run.checkout.with_name("second")
    git(run.root, "branch", run.branch)
    with pytest.raises(GitError, match="already exists"):
        candidate.prepare(run)
    assert not run.checkout.exists()
    git(run.root, "remote", "set-url", "origin", "wrong-remote")
    with pytest.raises(GitError, match="origin changed"):
        candidate.prepare(run)


def test_interrupted_setup_needs_approval_only_for_incomplete_command(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = run.preview.target.config.project.model_copy(
        update={
            "setup": ("echo ok >> ../first.log", "echo ran >> ../second.log && test -e ../fixed")
        }
    )
    config = run.preview.target.config.model_copy(update={"project": project})
    run.preview = run.preview.model_copy(
        update={"target": run.preview.target.model_copy(update={"config": config})}
    )
    records.claim(run)
    with pytest.raises(DeliveryError, match="Setup failed"):
        preparation.prepare(run)
    pending = records.load(run.common, run.id)
    assert pending.setup_in_progress and pending.setup_completed == 1 and not pending.attempts
    with pytest.raises(approval.NeedsTerminalError):
        preparation.prepare(pending)
    monkeypatch.setattr(approval, "confirm_action", Mock(return_value=True))
    parent = run.root.parent
    (parent / "fixed").touch()
    preparation.prepare(pending)
    preparation.prepare(pending)
    assert pending.setup_completed == 2
    assert (parent / "first.log").read_text() == "ok\n"
    assert (parent / "second.log").read_text() == "ran\nran\n"


def test_crossby_structured_review_has_one_attempt_per_call(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready(run)
    for problem in ("prose", "wrong-tool", "denied", "timeout", "invalid", "blank", None):
        check_review_attempt(run, monkeypatch, problem)


def check_review_attempt(run: Run, monkeypatch: pytest.MonkeyPatch, problem: str | None) -> None:
    before = len(run.attempts)
    data = PASS.model_dump(mode="json")
    if problem == "invalid":
        data["findings"] = [{"description": "x", "paths": [], "blocking": "true"}]
    if problem == "blank":
        data["summary"] = "   "
    result = api.AskResult(
        status=api.AskStatus.TIMED_OUT if problem == "timeout" else api.AskStatus.SUCCEEDED,
        delivery="prompt",
        duration_seconds=1,
        usage=api.UsageReport(
            source="fixture", input_tokens=18, output_tokens=2, total_tokens=20, complete=True
        ),
        provenance=api.CliProvenance(
            tool=AIToolID.CODEX if problem == "wrong-tool" else AIToolID.CLAUDE
        ),
        denials=("read",) if problem == "denied" else (),
        error="Timed out" if problem == "timeout" else None,
        output=None
        if problem == "timeout"
        else api.TextOutput(text="Looks good")
        if problem == "prose"
        else api.JsonOutput(value=data),
    )
    call = Mock(return_value=result)
    monkeypatch.setattr(api, "ask", call)
    usage = Mock()
    monkeypatch.setattr(api, "record_usage_attempt", usage)
    person = run.preview.recipe.writer

    def review() -> Assessment:
        return runtime.review(run, "implementation_review", person, "fixture", number=1)

    if problem not in (None, "denied"):
        with pytest.raises(DeliveryError):
            review()
    else:
        assert review() == PASS
    req = call.call_args.args[0]
    assert req.response_schema == Assessment.model_json_schema()
    assert req.require_blocked == {
        api.RestrictionChannel.FILE_EDITS,
        api.RestrictionChannel.SHELL_WRITES,
    }
    attempts = records.load(run.common, run.id).attempts
    assert len(attempts) == before + 1, problem
    attempt = attempts[-1]
    assert (attempt.outcome == "succeeded") == (problem in (None, "denied"))
    assert attempt.round == 1 and not attempt.focused and attempt.finished
    assert attempt.usage and attempt.usage.total_tokens == 20
    assert usage.call_args.args[0].attempt_id == attempt.id
    assert usage.call_args.args[0].outcome == attempt.outcome
    if problem == "timeout":
        assert attempt.outcome == "timed_out"
    if problem == "denied":
        assert attempt.warning and "read" in attempt.warning
    if problem == "wrong-tool":
        assert attempt.outcome == "failed"


def test_correction_before_early_exit_is_a_new_submission(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = shlex.join([sys.executable, "-I", "-m", "wade", "submit"])
    fake_writer(
        run.root, monkeypatch, f"echo first > retry.py\n{command}\necho second > retry.py\n"
    )
    monkeypatch.setattr(approval, "confirm_action", Mock(return_value=True))
    advance = Mock(
        side_effect=[
            Reply(kind="repair", message="Make it bounded."),
            Reply(kind="published", message="ok"),
        ]
    )
    assert controller.start(run.root, run.preview, advance, continuation="test").kind == "parked"
    saved = controller.select(run.root, task_id="42")
    assert saved and saved.reply_fingerprint != saved.fingerprint
    fake_writer(run.root, monkeypatch, command + "\n")
    assert controller.resume(saved, advance).kind == "published"
    assert advance.call_count == 2


def test_decision_is_bound_to_the_actual_content(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    ready(run)
    handoff.submit(run.checkout, wait=0)
    question = Authorization(action="approve", evidence="submitted", description="Approve review?")
    decision = Reply(kind="decision", message="Review limit reached.", question=question)
    controller._step(run, lambda _: decision)
    monkeypatch.setattr(approval, "confirm_action", Mock(return_value=True))
    handoff.answer(run)
    (run.checkout / "changed.py").write_text("later\n")
    with pytest.raises(DeliveryError, match="no longer matches"):
        handoff.take_answer(run)
    assert records.load(run.common, run.id).approvals == []


def test_interrupted_closing_can_finish_without_another_writer(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready(run)
    (run.checkout / "changes.py").write_text("done\n")
    handoff.submit(run.checkout, wait=0)
    assert handoff.take_submission(run)
    run.controller = None
    records.save(run)
    monkeypatch.setattr(controller, "_serve", Mock(side_effect=AssertionError("No new writer")))
    advance = Mock(return_value=Reply(kind="published", message="Delivered"))
    assert controller.resume(run, advance).kind == "published"
    assert controller.resume(run, advance).kind == "published"
    advance.assert_called_once()
    assert not records.load(run.common, run.id).attempts


def test_setup_changes_cannot_become_approved_by_parking(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = run.preview.target.config
    setup = config.project.model_copy(update={"setup": ("echo unplanned >> README.md",)})
    target = run.preview.target.model_copy(
        update={"config": config.model_copy(update={"project": setup})}
    )
    run.preview = run.preview.model_copy(update={"target": target})
    start = Mock(side_effect=AssertionError("Must not launch a writer before confirmation"))
    monkeypatch.setattr(controller, "_serve", start)
    with pytest.raises(DeliveryError, match="Setup changed"):
        controller._drive(run, Mock(), resume=False)
    with pytest.raises(approval.NeedsTerminalError):
        controller.resume(run, Mock())
    assert (run.checkout / "README.md").read_text().count("unplanned") == 1
    assert not start.called


def test_inspection_cannot_freeze_a_missing_budget(project: Path) -> None:
    assert records.pr_budget(PR, None).limit == 0
    assert not (Path.home() / ".wade/delivery/published").exists()
    choice = ReviewChoice(runner="github", max_rounds=2, reviewers=("user",))
    assert records.pr_budget(PR, choice).limit == 2


def test_retry_waits_for_the_same_closing_request(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready(run)
    handoff.submit(run.checkout, wait=0)
    assert handoff.take_submission(run)
    reply = Reply(kind="repair", message="Add a test.")
    advance = Mock(return_value=reply)

    def tick(_: float) -> None:
        controller._advance(run, advance)

    monkeypatch.setattr(handoff.time, "sleep", tick)
    assert handoff.submit(run.checkout, wait=1) == reply
    advance.assert_called_once()


def test_late_edit_does_not_get_bound_to_a_review_or_decision(run: Run) -> None:
    ready(run)
    handoff.submit(run.checkout, wait=0)

    def changed_while_reviewing(current: Run) -> Reply:
        (current.checkout / "late").write_text("new work\n")
        return Reply(
            kind="decision",
            message="Approve?",
            question=Authorization(
                action="extend", evidence="original", description="Another round?"
            ),
        )

    controller._step(run, changed_while_reviewing)
    assert run.phase == "parked" and run.fingerprint != candidate.fingerprint(run)
    assert handoff.submit(run.checkout).kind == "parked"
    assert not run.approvals


def test_declined_decision_can_be_revisited_without_a_new_writer(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready(run)
    handoff.submit(run.checkout, wait=0)
    question = Authorization(action="extend", evidence="abc", description="Extend one round?")
    controller._step(run, lambda _: Reply(kind="decision", message="Use resume", question=question))
    monkeypatch.setattr(approval, "confirm_action", Mock(side_effect=[False, True]))
    handoff.answer(run)
    assert handoff.take_answer(run)
    assert run.phase == "parked" and not run.approvals
    run.controller = None
    records.save(run)
    monkeypatch.setattr(controller, "_serve", Mock(side_effect=AssertionError("No writer needed")))
    assert (
        controller.resume(run, lambda _: Reply(kind="published", message="ok")).kind == "published"
    )
    assert records.load(run.common, run.id).approvals == [question]


def test_changed_while_answering_does_not_post_an_answer(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready(run)
    handoff.submit(run.checkout, wait=0)
    question = Authorization(action="extend", evidence="abc", description="Extend one round?")
    controller._step(run, lambda _: Reply(kind="decision", message="Use resume", question=question))

    def edit(*args: str) -> bool:
        (run.checkout / "late").write_text("new work")
        return True

    monkeypatch.setattr(approval, "confirm_action", edit)
    with pytest.raises(DeliveryError, match="changed"):
        handoff.answer(run)
    assert not (run.common / ".wade/delivery/answers").exists()


@pytest.mark.parametrize(
    ("tool", "model", "level", "detail"),
    [
        (AIToolID.VSCODE, None, None, "interactive CLI"),
        (AIToolID.ANTIGRAVITY_CLI, None, "max", "effort"),
    ],
)
def test_no_lossy_interactive_launch(
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
    tool: AIToolID,
    model: str | None,
    level: str | None,
    detail: str,
) -> None:
    monkeypatch.setattr(runtime.AbstractAITool, "detect_installed", lambda: [tool])
    writer = run.preview.recipe.writer.model_copy(
        update={"tool": tool, "model": model, "effort": level}
    )
    choice = run.preview.recipe.model_copy(update={"writer": writer})
    with pytest.raises(DeliveryError, match=detail):
        runtime.preflight(run.preview.model_copy(update={"recipe": choice}), run.root)
    assert not run.checkout.exists()


def test_native_model_alias_reaches_planner_and_writer(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = run.preview.recipe.writer.model_copy(update={"model": "opus", "effort": "high"})
    run.preview = run.preview.model_copy(
        update={
            "recipe": run.preview.recipe.model_copy(update={"writer": person, "planner": person})
        }
    )
    runtime.check_choice(person, runtime.AbstractAITool.get(person.tool))
    plan = plan_runtime._request(person, run.root, "Plan")
    assert plan.model == "opus" and plan.effort == "high"
    ready(run)
    run.controller, run.writer = os.getppid(), os.getpid()
    records.save(run)
    monkeypatch.chdir(run.checkout)
    launch = Mock(return_value=0)
    monkeypatch.setattr(runtime, "interactive", launch)
    assert writer.launch(run.id) == 0
    assert launch.call_args.kwargs["model"] == "opus"
    assert launch.call_args.kwargs["effort"] == "high"


def test_parked_reply_cannot_end_a_replacement_writer(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready(run)
    handoff.submit(run.checkout, wait=0)
    controller._step(
        run, lambda _: Reply(kind="parked", message="Offline. Retry after reconnecting.")
    )
    run.controller = None
    records.save(run)
    assert handoff.submit(run.checkout).kind == "parked"
    command = shlex.join([sys.executable, "-I", "-m", "wade", "submit"])
    fake_writer(run.root, monkeypatch, command + "\n")
    advance = Mock(return_value=Reply(kind="published", message="ok"))
    assert controller.resume(run, advance).kind == "published"
    advance.assert_called_once()


@pytest.mark.parametrize("later", [False, True])
def test_interrupted_before_claim_keeps_only_submitted_content(
    run: Run, monkeypatch: pytest.MonkeyPatch, later: bool
) -> None:
    ready(run)
    edit = run.checkout / "retry.py"
    edit.write_text("submitted\n")
    run.attempts.append(
        Attempt(stage="writer", participant=run.preview.recipe.writer, material="test")
    )
    records.save(run)
    assert handoff.submit(run.checkout, wait=0).kind == "progress"
    run.controller = None
    records.save(run)
    if later:
        edit.write_text("later\n")
    prompt = Mock(return_value=False)
    monkeypatch.setattr(approval, "confirm_action", prompt)
    monkeypatch.setattr(controller, "_serve", Mock(side_effect=AssertionError("No writer needed")))
    advance = Mock(return_value=Reply(kind="published", message="ok"))
    result = controller.resume(run, advance)
    (prior,) = records.load(run.common, run.id).attempts
    assert prior.outcome == "cancelled" and prior.finished is not None
    assert not list((run.checkout / ".wade/handoff").glob("*.json"))
    if later:
        assert result.kind == "parked" and edit.read_text() == "later\n"
        prompt.assert_called_once()
        assert "retry.py" in prompt.call_args.args[0] and "handoff" not in prompt.call_args.args[0]
        advance.assert_not_called()
    else:
        assert result.kind == "published"
        prompt.assert_not_called()
        advance.assert_called_once()


def test_late_edits_before_claim_never_enter_review(run: Run) -> None:
    ready(run)
    edit = run.checkout / "work.py"
    edit.write_text("first\n")
    handoff.submit(run.checkout, wait=0)
    edit.write_text("later\n")
    advance = Mock(return_value=Reply(kind="published", message="ok"))
    controller._step(run, advance)
    assert run.phase == "parked" and edit.read_text() == "later\n"
    advance.assert_not_called()


def test_downstream_links_between_paragraphs_leave_the_brief_intact() -> None:
    task = Task(id="42", title="Two paragraphs", body="Retry once.\n\nKeep the timeout.")
    inserted = (
        "Retry once.\n\n<!-- wade:deps:start -->\n## Dependencies\n\n"
        "**Blocks:** #99\n<!-- wade:deps:end -->\n\nKeep the timeout."
    )
    assert scope_digest(task.model_copy(update={"body": inserted})) == scope_digest(task)
    note = inserted.replace("#99", "a second retry during shutdown.")
    assert scope_digest(task.model_copy(update={"body": note})) != scope_digest(task)
