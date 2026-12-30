"""Adopt original commits and dirty files through the normal CLI against a bare remote."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest

from tests.integration import test_delivery, test_delivery_status, test_planning
from tests.integration.delivery_project import PASS, PR, fake_writer, git
from tests.integration.test_delivery import BLOCK, SUBMIT, Host, invoke, response
from wade.git import candidate
from wade.models.job import JobRequest
from wade.models.recipe import Scaffold
from wade.providers import delivery as github
from wade.services import daily, jobs, personal, registration
from wade.services.approval import confirm_action as terminal_confirm
from wade.services.delivery import adoption, planned_tasks, records

host = test_delivery.host


@pytest.fixture
def source(host: Host, monkeypatch: pytest.MonkeyPatch) -> Host:
    root = host.root
    fake_writer(root, monkeypatch, "echo unexpected > ../writer\nexit 1\n")
    git(root, "restore", "--", ".agents/skills/implement-test/SKILL.md")
    git(root, "switch", "-c", "manual")
    (root / "fix.py").write_text("first\n")
    return host


def original(root: Path) -> tuple[str, ...]:
    return (
        git(root, "rev-parse", "HEAD"),
        git(root, "branch", "--show-current"),
        git(root, "diff", "--binary"),
        git(root, "diff", "--cached", "--binary"),
        git(root, "status", "--porcelain"),
        git(root, "stash", "list"),
    )


def test_linked_work_preserves_index_working_files_and_commits(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = source.root
    test_delivery_status.register(monkeypatch)
    invoke("link", "42")
    git(root, "add", "fix.py")
    git(root, "commit", "-m", "fix: begin in a separate editor")
    (root / "fix.py").write_text("staged\n")
    git(root, "add", "fix.py")
    (root / "fix.py").write_text("final\n")
    (root / "test file.bin").write_bytes(b"first\0last")
    (root / ".git/info/exclude").write_text("ignored.txt\n")
    (root / "ignored.txt").write_text("private")
    hook = root / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\npwd >> ../commit-in\n")
    hook.chmod(0o755)
    before = original(root)
    objects = git(root, "count-objects", "-v")
    data = json.loads(invoke("adopt", "--json"))
    assert data["task"]["key"]["task_id"] == "42"
    assert data["task"]["recipe"]["name"] == "quick-fix"
    assert data["changes"]["paths"] == ["fix.py", "test file.bin"]
    preview = invoke("adopt", "--diff", "--preview")
    assert "begin in a separate editor" in preview and "+final" in preview
    assert not source.prompt.called and not records.history(root / ".git")
    assert git(root, "count-objects", "-v") == objects
    assert original(root) == before
    out = invoke("adopt")
    assert "Ready for review" in out, out
    saved = source.saved()
    assert saved.adoption and saved.adoption.applied and saved.publication.delivered
    assert saved.pr == PR and saved.branch == "wade/42"
    assert (root.parent / "commit-in").read_text().splitlines() == [str(saved.checkout)]
    assert [a.stage for a in saved.attempts] == ["implementation_review"]
    assert saved.checks[0].passed and source.review.call_count == 1
    assert git(root, "merge-base", before[0], saved.branch) == before[0]
    assert (saved.checkout / "fix.py").read_text() == "final\n"
    assert (saved.checkout / "test file.bin").read_bytes() == b"first\0last"
    assert not (saved.checkout / "ignored.txt").exists()
    assert original(root) == before and not (root.parent / "writer").exists()
    assert "Start a writer only for repairs" in source.prompt.call_args.args[0]
    assert "PR #107" in invoke("resume", "--pr", "107")
    assert source.review.call_count == 1


@pytest.mark.parametrize("decision", ["decline", "drift", "noninteractive"])
def test_approval_does_not_grant_authority_over_new_edits(
    source: Host, monkeypatch: pytest.MonkeyPatch, decision: str
) -> None:
    root = source.root

    def confirm(*_: str) -> bool:
        if decision == "drift":
            (root / "fix.py").write_text("later\n")
            return source.prompt.call_count == 1
        return False

    source.prompt.side_effect = confirm
    if decision == "noninteractive":
        from wade.services import approval

        monkeypatch.setattr(approval, "can_confirm", lambda: False)
        monkeypatch.setattr(approval, "confirm_action", terminal_confirm)
    objects = git(root, "count-objects", "-v")
    result = invoke("adopt", "42", code=1 if decision == "noninteractive" else 0)
    assert git(root, "count-objects", "-v") == objects
    assert {
        "decline": "Launch declined",
        "drift": "Launch declined",
        "noninteractive": "WADE_DECISION",
    }[decision] in result
    assert not records.history(root / ".git") and not source.mutations
    assert not (root.parent / "repo-wade-42").exists()
    assert not source.review.called
    assert (root / "fix.py").read_text() == ("later\n" if decision == "drift" else "first\n")


def test_repair_goes_to_separate_writer_only_after_blocker(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    source.review.side_effect = [response(BLOCK), response(PASS)]
    fake_writer(
        source.root,
        monkeypatch,
        f"grep first fix.py\necho repaired > fix.py\n{SUBMIT} > ../result\n",
    )
    assert "Ready for review" in invoke("adopt", "42")
    saved = source.saved()
    assert saved.repairs == 1 and source.review.call_count == 2
    assert [a.stage for a in saved.attempts] == [
        "implementation_review",
        "writer",
        "implementation_review",
    ]
    assert (source.root / "fix.py").read_text() == "first\n"
    assert (saved.checkout / "fix.py").read_text() == "repaired\n"


def test_new_markdown_task_is_separate_and_idempotent(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = source.root
    args = ("adopt", "--title", "Reduce the retry limit", "--recipe", "quick-fix")
    before = original(root)
    proposal = json.loads(invoke(*args, "--json"))["proposed"]
    assert "ISSUES.md" in proposal["destination"] and proposal["title"] == args[2]
    assert original(root) == before and not source.prompt.called
    source.prompt.return_value = False
    assert "No task created" in invoke(*args)
    assert original(root) == before

    def check_branch(repository: str, branch: str) -> None:
        assert repository == PR.repository
        assert branch == "wade/" + (root / "ISSUES.md").read_text().split("## #")[-1].split()[0]

    monkeypatch.setattr(github, "find", check_branch)
    source.prompt.side_effect = [True, False]
    assert "Launch declined" in invoke(*args)
    assert not records.history(root / ".git")
    source.prompt.side_effect = [True, True]
    result = invoke(*args)
    assert "Ready for review" in result, result
    assert (root / "ISSUES.md").read_text().count(args[2]) == 1
    saved = records.history(root / ".git")[0]
    assert saved.preview.task.title == args[2]
    assert args[2] not in (saved.checkout / "ISSUES.md").read_text()
    assert candidate.branch_tip(root, saved.branch) == saved.head


@pytest.mark.parametrize("delivered", [True, False])
def test_lost_creation_response_recovers_the_same_task(
    source: Host, monkeypatch: pytest.MonkeyPatch, delivered: bool
) -> None:
    if delivered:  # WADE has worked in this repository, but never adopted anything.
        (source.root / ".git/.wade/delivery/runs").mkdir(parents=True)
    create = planned_tasks.create_in
    args = ("adopt", "--title", "Keep this change", "--recipe", "quick-fix")
    tracker = source.root / "ISSUES.md"
    monkeypatch.setattr(github, "find", lambda *_: None)
    with monkeypatch.context() as lost:

        def timeout(*args: Any, **kwargs: Any) -> None:
            create(*args, **kwargs)
            raise TimeoutError

        lost.setattr(planned_tasks, "create_in", timeout)
        lost.setattr(planned_tasks, "find_in", lambda *_: pytest.fail("Unnecessary search"))
        assert "Check the tracker" in invoke(*args, code=1)
    assert tracker.read_text().count(args[2]) == 1
    source.prompt.side_effect = [True, False]
    assert "Launch declined" in invoke(*args)
    monkeypatch.setattr(planned_tasks, "find_in", lambda *_: pytest.fail("Already recovered"))
    source.prompt.side_effect = [True, False]
    assert "Launch declined" in invoke(*args)
    assert tracker.read_text().count(args[2]) == 1
    assert not records.history(source.root / ".git")


def test_unknown_recipe_does_not_create_a_task(source: Host) -> None:
    before = original(source.root)
    assert "Unknown recipe" in invoke("adopt", "--recipe", "missing", code=1)
    assert original(source.root) == before and not source.prompt.called


def existing_pr(source: Host, *, draft: bool = True) -> None:
    git(source.root, "add", "fix.py")
    git(source.root, "commit", "-m", "fix: existing contribution")
    git(source.root, "push", "-u", "origin", "manual")
    source.expected_branch = "manual"
    assert (
        github.create(
            PR.repository,
            "repo",
            "manual",
            "integration",
            "Retry once",
            "Reviewer notes",
            draft=draft,
        )
        == PR
    )
    source.mutations.clear()


def test_an_active_terminal_delivery_holds_its_shared_task_across_checkouts(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    existing_pr(source)
    assert "Ready for review" in invoke("adopt", "42", "--pr", "107")
    first = source.saved()
    first.controller = os.getpid()
    records.save(first)
    assert first.pr
    another_pull = first.model_copy(update={"pr": first.pr.model_copy(update={"number": 108})})
    with pytest.raises(records.DeliveryError, match="different PR"):
        records.conflict(another_pull)
    scaffold = Scaffold(
        pr=another_pull.pr,
        repository_id="source",
        node_id="draft",
        branch="manual",
        base="integration",
        head="a" * 40,
        body_digest="b" * 64,
    )
    draft = first.model_copy(
        update={
            "pr": None,
            "preview": first.preview.model_copy(update={"scaffold": scaffold}),
            "publication": first.publication.model_copy(update={"confirmed": None}),
        }
    )
    with pytest.raises(records.DeliveryError, match="different PR"):
        records.conflict(draft)
    assert "delivery is still running" in invoke("repo", "remove", "client", code=1)
    other = source.root.parent / "other"
    git(source.root, "clone", "-q", str(source.root), str(other))
    invoke("repo", "add", str(other), "--as", "other")
    registration = personal.by_alias("other")
    contender = first.model_copy(
        update={
            "id": "a" * 32,
            "common": registration.common_dir,
            "root": registration.root,
            "pr": None,
            "adoption": None,
        }
    )
    with pytest.raises(jobs.JobError, match="Another repository"):
        records.claim(contender)
    with pytest.raises(jobs.JobError, match="Another repository"):
        jobs.launch(
            JobRequest(kind="start", registration=registration, task=first.preview.key),
            label="Start",
            subject="Shared task",
        )
    assert not records.history(registration.common_dir)
    # A previously published owner still reserves its PR after its controller stops.
    first.controller = None
    records.save(first)
    adopted = contender.model_copy(update={"pr": first.pr, "adoption": first.adoption})
    with pytest.raises(records.DeliveryError, match="delivery in another registered repository"):
        records.claim(adopted)


def test_a_terminal_claim_rechecks_registration_after_waiting_for_the_launch_lock(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    existing_pr(source)
    assert "Ready for review" in invoke("adopt", "42", "--pr", "107")
    first = source.saved()
    contender = first.model_copy(update={"id": "a" * 32})
    launch = jobs.launching

    @contextmanager
    def after_removal(common: Path) -> Iterator[None]:
        state = personal.registry()
        with personal.registry_lock():
            personal.save_registry(state.model_copy(update={"projects": ()}))
        with launch(common):
            yield

    monkeypatch.setattr(jobs, "launching", after_removal)
    with pytest.raises(records.DeliveryError, match="Registration changed"):
        records.claim(contender)
    assert [saved.id for saved in records.history(first.common)] == [first.id]


def test_enrolling_a_checkout_waits_for_its_standalone_delivery_to_finish(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing_pr(source)
    lock_checkout = records.claim_lock

    def while_legacy_locked(common: Path) -> Any:
        with pytest.raises(BlockingIOError), personal.legacy_registry_lock(blocking=False):
            pytest.fail("An older registrar can still enter")
        return lock_checkout(common)

    with monkeypatch.context() as standalone:
        unavailable = Mock(side_effect=PermissionError("The home directory is read-only"))
        standalone.setattr(personal, "registry_lock", unavailable)
        standalone.setattr(records, "claim_lock", while_legacy_locked)
        assert "Ready for review" in invoke("adopt", "42", "--pr", "107")
        unavailable.assert_not_called()
    first = source.saved()
    first.controller = os.getpid()
    records.save(first)
    with personal.registry_lock(), monkeypatch.context() as terminal:
        terminal.setattr(tempfile, "tempdir", str(source.root.parent))
        with pytest.raises(BlockingIOError), personal.registry_lock(blocking=False):
            pytest.fail("The registry has another owner")
    monkeypatch.setattr(registration, "confirm_action", lambda *_: True)
    assert "delivery is still running" in invoke("repo", "add", "--as", "client", code=1)
    assert not personal.registry().projects


def test_a_terminal_cannot_adopt_a_pull_request_held_by_another_action(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing_pr(source, draft=False)
    offer = adoption.inspect(
        source.root, "42", pr=107, base=None, title=None, recipe=None, use_brief=False, diff=False
    )
    with adoption.reserve_pull(offer):
        assert "Existing PR #107" in invoke("adopt", "42", "--pr", "107", "--preview")
        another_temp = source.root.parent / "another-temp"
        another_temp.mkdir()
        with monkeypatch.context() as terminal:
            terminal.setattr(tempfile, "tempdir", str(another_temp))
            refused = invoke("adopt", "42", "--pr", "107", code=1)
        assert "already adopting this pull request" in refused
    assert not source.prompt.called and not source.mutations
    assert not records.history(source.root / ".git")


def test_parked_task_on_an_older_pr_number_does_not_claim_a_new_delivery(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(source.root, monkeypatch, f"echo one > one.py\n{SUBMIT} > ../first\n")
    assert "Ready for review" in invoke("implement", "42")
    old = source.saved()
    assert old.publication.confirmed
    old.phase = "parked"
    old.publication.confirmed = old.publication.confirmed.model_copy(update={"node_id": "old"})
    records.save(old)
    source.pull.clear()
    existing_pr(source, draft=False)
    assert "Ready for review" in invoke("adopt", "43", "--pr", "107")
    with patch.object(github, "read", wraps=github.read) as read:
        current = json.loads(invoke("resume", "--pr", "107", "--json"))
        read.assert_called_once_with(PR)
    assert current["preview"]["key"]["task_id"] == "43"
    source.prompt.return_value = False
    with patch.object(github, "read", wraps=github.read) as read:
        invoke("resume", "--pr", "107", "--work", "Add a test")
        read.assert_called_once_with(PR)
    assert json.loads(invoke("resume", "42", "--offline", "--json"))["id"] == old.id
    assert records.load(old.common, old.id).phase == "parked"


@pytest.mark.parametrize("explicit", [False, True])
def test_existing_pr_keeps_human_notes_original_checkout_and_remote_identity(
    source: Host, monkeypatch: pytest.MonkeyPatch, explicit: bool
) -> None:
    root = source.root
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(source, monkeypatch)
    existing_pr(source, draft=not explicit)
    if explicit:
        git(root, "switch", "trunk")
    (root / "fix.py").write_text("outside\n")
    before = original(root)
    args = ["adopt", "42", *(["--pr", "107"] if explicit else [])]
    assert "Existing PR #107" in invoke(*args, "--preview")
    out = invoke(*args)
    assert "Ready for review" in out, out
    saved = source.saved()
    assert saved.branch != "manual" and saved.destination_branch == "manual"
    assert ("mark the PR ready" in source.prompt.call_args.args[0]) == (not explicit)
    assert source.mutations == (
        ["updatePullRequest"]
        if explicit
        else ["updatePullRequest", "markPullRequestReadyForReview"]
    )
    assert "Reviewer notes" in str(source.pull["body"])
    assert saved.pr == PR and saved.head == candidate.branch_tip(root, "manual")
    view = daily.collect("client")
    [work] = [w for w in view.work if w.task and w.task.key == saved.preview.key]
    assert not work.uncertain and [p.key for p in work.pulls] == [PR]
    assert "delivery PR unavailable" not in view.model_dump_json()
    assert (saved.checkout / "fix.py").read_text() == ("first\n" if explicit else "outside\n")
    assert before == original(root)
    assert "already has a delivery" in invoke(*args, code=1)
    fake_writer(root, monkeypatch, f"echo revised > fix.py\n{SUBMIT} > ../after\n")
    out = invoke("resume", "--pr", "107", "--work", "Handle an early return too")
    assert "Ready for review" in out, out
    assert before == original(root)
    assert candidate.branch_tip(root, "manual") == source.saved().head
    assert git(root, "show", "origin/manual:fix.py") == "revised"


def test_existing_closing_reference_does_not_choose_whether_to_create_a_task(source: Host) -> None:
    existing_pr(source, draft=False)
    source.pull["body"] = "Closes #88"
    before = original(source.root)
    args = ("adopt", "--title", "New issue", "--recipe", "quick-fix")
    source.prompt.side_effect = [False, True, False]
    assert "No task created" in invoke(*args)
    assert original(source.root) == before and not source.mutations
    assert "Launch declined" in invoke(*args)
    assert (source.root / "ISSUES.md").read_text().count("New issue") == 1
    assert source.pull["body"] == "Closes #88" and not source.mutations


def test_task_confirmation_preserves_recipe_and_preview_choices(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wade.services import approval

    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    monkeypatch.setattr(approval, "confirm_action", terminal_confirm)
    out = invoke("adopt", "--recipe", "feature", "--use-brief", "--edit", code=1)
    assert "WADE_DECISION" in out and "--title" in out
    assert "--recipe feature" in out and "--use-brief" in out and "--edit" in out


def test_local_creation_failure_does_not_suggest_an_issue_exists(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = original(source.root)
    monkeypatch.setattr("wade.utils.safe_state.atomic_write_state_file", lambda *_: False)
    out = invoke("adopt", "--title", "Retry once", code=1)
    assert "Cannot save the task request" in out and "Check the tracker" not in out
    assert original(source.root) == before and not source.mutations


def test_resume_verifies_the_resolved_copy_once_without_a_writer(source: Host) -> None:
    root = source.root
    git(root, "branch", "outside")
    test_delivery.change_base(source, "fix.py", "other change\n")
    git(root, "switch", "outside")
    (root / "fix.py").write_text("my change\n")
    before = original(root)
    out = invoke("adopt", "42", code=1)
    saved = source.saved()
    assert "Inspect the copied edits" in out
    assert saved.adoption and saved.adoption.applied and git(saved.checkout, "ls-files", "-u")
    assert "Resolve and stage" in invoke("resume", "42", code=1)
    assert not source.mutations and original(root) == before
    (saved.checkout / "fix.py").write_text("combined\n")
    git(saved.checkout, "add", "fix.py")
    out = invoke("resume", "42")
    assert "Ready for review" in out, out
    assert original(root) == before and source.review.call_count == 1
    assert git(saved.checkout, "show", "HEAD:fix.py") == "combined"
    assert not (root.parent / "writer").exists()
    assert [a.stage for a in source.saved().attempts] == ["implementation_review"]


def test_adopt_on_a_planning_draft_keeps_the_developers_local_branch(source: Host) -> None:
    root = source.root
    invoke("plan", "--issue", "42", "--from", test_planning.file(source))
    invoke("plan", "--resume", test_planning.saved(source).id, "--publish", "--drafts")
    git(root, "switch", "-c", "wade/42", "origin/wade/42")
    before = original(root)
    result = invoke("adopt", "42")
    assert "Ready for review" in result, result
    saved = source.saved()
    assert saved.pr == PR and saved.branch == "wade/42-adopt"
    assert saved.destination_branch == "wade/42"
    assert source.mutations.count("createPullRequest") == 1
    assert candidate.branch_tip(root, "wade/42") == saved.head
    assert original(root) == before


def test_closing_commits_are_in_the_push_question(source: Host) -> None:
    root = source.root
    (root / "fix.py").unlink()
    assert "Nothing to adopt" in invoke("adopt", "42", code=1)
    (root / "fix.py").write_text("first\n")
    git(root, "add", "fix.py")
    git(root, "commit", "-m", "Closes #43")
    assert "Ready for review" in invoke("adopt", "42")
    assert "example/test#43" in source.push.call_args.args[-1]
    assert source.push.call_count == 1


def test_hook_and_closure_share_one_push_choice(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = source.root
    hook = root / ".githooks/pre-commit"
    hook.parent.mkdir()
    hook.write_text("#!/bin/sh\nexit 0\n")
    git(root, "add", "fix.py", ".githooks/pre-commit")
    git(root, "commit", "-m", "Fixes #12")
    before = original(root)
    monkeypatch.setattr(test_delivery.gates, "push", test_delivery.confirm_push)
    source.prompt.side_effect = lambda question, *args: not question.startswith("Push to ")
    assert "Push declined" in invoke("adopt", "42")
    saved = source.saved()
    question = source.prompt.call_args.args[0]
    assert ".githooks/pre-commit" in question and "example/test#12" in question
    assert not source.mutations and not candidate.branch_tip(root, saved.destination_branch)
    source.prompt.side_effect = None
    source.prompt.return_value = True
    assert "Ready for review" in invoke("resume", "42")
    assert source.saved().publication.pushed == saved.head and original(root) == before


def test_adoption_preserves_a_staged_gitlink(source: Host) -> None:
    root = source.root
    first = git(root, "rev-parse", "HEAD")
    git(root, "update-index", "--add", "--cacheinfo", "160000", first, "lib")
    git(root, "commit", "-m", "Introduce library pointer")
    (root / "lib").mkdir()
    next_id = git(root, "rev-parse", "HEAD")
    git(root, "update-index", "--cacheinfo", "160000", next_id, "lib")
    before = original(root)
    assert "Ready for review" in invoke("adopt", "42")
    run = source.saved()
    assert git(root, "rev-parse", f"{run.head}:lib") == next_id
    assert next_id in source.push.call_args.args[-1]
    assert original(root) == before


def test_plan_pause_keeps_the_approved_work_even_when_source_moves(
    source: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    source.review.side_effect = [
        response(test_planning.BLOCK),
        response(test_planning.CLEAN),
        response(PASS),
    ]
    first = test_planning.file(source)
    test_planning.planner(source, monkeypatch, f'{SUBMIT} --plan - < "{first}"')
    out = invoke("adopt", "42", "--recipe", "feature")
    assert "Specify rollback" in out, out
    saved = source.saved()
    assert saved.adoption and not saved.adoption.applied
    assert not (saved.checkout / "fix.py").exists()
    (source.root / "fix.py").write_text("later changes\n")
    test_planning.file(source, test_planning.PLAN + "\n## Rollback\nRevert the cap.\n")
    out = invoke("resume", "42")
    assert "Ready for review" in out, out
    assert source.saved().id == saved.id
    assert (saved.checkout / "fix.py").read_text() == "first\n"
    assert (source.root / "fix.py").read_text() == "later changes\n"
    assert not (source.root.parent / "writing.log").exists()


@pytest.mark.parametrize("history", [False, True])
def test_omitted_paths_are_not_disclosed_in_the_preview(source: Host, history: bool) -> None:
    root = source.root
    test_delivery.change_base(
        source, ".wade.yml", test_delivery.CONFIG + "\nexclude:\n  paths: ['private/**']\n"
    )
    (root / "private").mkdir()
    (root / "private/secret.txt").write_text("secret material")
    if history:
        git(root, "add", "private/secret.txt")
        git(root, "commit", "-m", "chore: local notes")
        git(root, "rm", "--", "private/secret.txt")
        git(root, "commit", "-m", "chore: remove local notes")
    out = invoke("adopt", "42", "--json", "--diff", code=1)
    assert "excluded paths" in out and "secret" not in out and not source.mutations


def test_squash_merged_work_is_not_delivered_again(source: Host) -> None:
    root = source.root
    git(root, "add", "fix.py")
    git(root, "commit", "-m", "fix: begin in a separate editor")
    source.pull = {
        "number": 107,
        "state": "MERGED",
        "headRefName": "manual",
        "headRefOid": git(root, "rev-parse", "HEAD"),
        "headRepository": {"nameWithOwner": "example/test"},
        "baseRefName": "main",
        "mergeCommit": {"oid": "0" * 40},
    }
    # Another branch took it. The one that this work targets still lacks it.
    assert "already merged" not in invoke("adopt", "42", "--preview")
    source.pull["mergeCommit"] = {"oid": git(root, "rev-parse", "origin/integration")}
    assert "PR #107 already merged" in invoke("adopt", "42", code=1)  # It arrived through main.
    source.pull.update(baseRefName="integration", mergeCommit=None)
    # GitHub usually removes the branch, so the commits look like work nobody published.
    assert "PR #107 already merged" in invoke("adopt", "42", code=1)
    assert not source.mutations and not source.prompt.called
    (root / "fix.py").write_text("second\n")
    assert "+second" in invoke("adopt", "42", "--diff", "--preview")
    git(root, "commit", "-am", "fix: continue")
    assert "+second" in invoke("adopt", "42", "--diff", "--preview")
