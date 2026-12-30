"""An independent comparison can propose work without a writer or a tracker write."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.models.ai import AIToolID

from tests.integration import test_delivery, test_delivery_status, test_planning, test_requirements
from tests.integration.delivery_project import TASKS, fake_writer, git
from tests.integration.test_delivery import Host, change_base, invoke
from wade.git.checkout import snapshot
from wade.git.scope import visible_patch
from wade.providers import delivery as github
from wade.providers import github as issues
from wade.services import approval, associations, registration
from wade.services.approval import confirm_action
from wade.services.delivery import planned_tasks
from wade.utils.filelock import file_lock
from wade.utils.http import HTTPClient

host = test_delivery.host
FOLLOW = {
    "title": "Measure retries",
    "body": "Record a retry count per request.",
    "complexity": "easy",
    "evidence": "retry.py stops at one attempt. No metric is emitted.",
}


def report(host: Host, *items: dict[str, str]) -> None:
    host.review.return_value = api.AskResult(
        status=api.AskStatus.SUCCEEDED,
        duration_seconds=1,
        delivery="prompt",
        provenance=api.CliProvenance(tool=AIToolID.CLAUDE),
        output=api.JsonOutput(value={"summary": "Retry covered.", "follow_ups": list(items)}),
    )


def run_check(host: Host, *args: str) -> str:
    report(host, FOLLOW)
    (host.root / "retry.py").write_text("bounded_call()\n")
    assert "Measure retries" in invoke("scope-check", *args)
    result = json.loads(invoke("scope-check", "--json", *args))
    assert len(result["follow_ups"]) == 1 and "bounded_call" not in str(result)
    return str(result["follow_ups"][0]["id"])


def test_checks_commits_index_and_local_work_without_touching_the_tracker(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = host.root
    change_base(host, "policy.md", test_requirements.DOCUMENT)
    test_requirements.link(host)
    test_delivery_status.register(monkeypatch)
    git(root, "switch", "-c", "manual")
    invoke("link", "42")
    file = root / "retry.py"
    file.write_text("first_version()\n")
    git(root, "add", "retry.py")
    git(root, "commit", "-m", "try it")
    (root / "test.py").write_text("test_retry()\n")
    git(root, "add", "test.py")
    (root / "notes").write_text("keep_me_local\n")
    (root / ".git/info/exclude").write_text("notes\n")
    (root / "outside").symlink_to(root.parent)
    before = git(root, "status", "--porcelain")
    preview = invoke("scope-check", "--preview")
    assert "integration" in preview and "policy.md" in preview and "notes" not in preview
    assert not host.review.called and not host.prompt.called
    report(host, FOLLOW)
    (root / "new.py").write_text("a_new_file()\n")
    assert "Retry covered." in invoke("scope-check")
    req = host.review.call_args.args[0]
    for expected in (
        "first_version",
        "test_retry",
        "a_new_file",
        "Keep one retry",
        "Only retry after a timeout",
    ):
        assert expected in req.prompt
    assert "keep_me_local" not in req.prompt
    assert req.workspace.path == req.inspection_root == root
    assert req.inspection_range and req.readable_dirs and not req.readable_dirs[0].exists()
    assert req.require_blocked == {
        api.RestrictionChannel.FILE_EDITS,
        api.RestrictionChannel.SHELL_WRITES,
    }
    assert req.response_schema and "follow_ups" in req.response_schema["properties"]
    assert "Measure retries" in invoke("scope-check")
    host.review.assert_called_once()
    host.prompt.assert_called_once()
    assert not host.mutations and (root / "ISSUES.md").read_text().count("## #") == 2
    assert git(root, "status", "--porcelain").replace("?? new.py\n", "") == before


def test_snooze_then_dismiss_one_suggestion_in_daily_work(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    invoke("link", "42")
    identity = run_check(host)
    assert identity in invoke("status")
    assert "Measure retries" in invoke("today")
    assert "Snoozed" in invoke("scope-check", "--snooze", identity)
    assert identity not in invoke("status")
    assert "Measure retries" not in invoke("today")
    from wade.services import scope_check

    monkeypatch.setattr(scope_check, "now", lambda: datetime.now(UTC) + timedelta(days=2))
    assert "Measure retries" in invoke("today")
    assert "Dismissed" in invoke("scope-check", "--dismiss", identity)
    assert "Measure retries" not in invoke("today")
    assert (host.root / "ISSUES.md").read_text() == TASKS
    host.review.assert_called_once()
    assert not host.mutations


def test_create_displays_payload_and_rechecks_before_one_append(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = run_check(host, "42")
    command = ("scope-check", "--create", identity)
    assert "Measure retries" in invoke(*command, "--preview")
    with monkeypatch.context() as blocked:
        blocked.setattr(approval, "can_confirm", lambda: False)
        blocked.setattr(approval, "confirm_action", confirm_action)
        assert "WADE_DECISION" in invoke(*command, code=1)
    path = host.root / "ISSUES.md"
    assert path.read_text() == TASKS
    created = invoke(*command).split()[3]
    question = host.prompt.call_args.args[0]
    assert str(path) in question and "Measure retries" in question and FOLLOW["body"] in question
    assert created in invoke(*command)
    assert path.read_text().startswith(TASKS) and path.read_text().count(f"## #{created}") == 1
    assert "Follow-up to #42" in path.read_text()
    assert not git(host.root, "diff", "--cached", "--name-only")
    assert host.prompt.call_count == 2 and not host.mutations


@pytest.mark.parametrize("drift", ["file", "task", "branch"])
def test_drift_during_approval_does_not_write(host: Host, drift: str) -> None:
    identity = run_check(host, "42")

    def change(*_: str) -> bool:
        if drift == "file":
            (host.root / "retry.py").write_text("different content on same path\n")
        elif drift == "task":
            (host.root / "ISSUES.md").write_text(TASKS.replace("one retry", "two retries"))
        else:
            git(host.root, "switch", "-c", "other")
        return True

    host.prompt.side_effect = change
    assert "changed" in invoke("scope-check", "--create", identity, code=1).lower()
    assert "Measure retries" not in (host.root / "ISSUES.md").read_text()


def test_parked_implementation_uses_its_own_scope_without_resuming(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, "echo retry > retry.py\n")
    assert "parked" in invoke("implement", "42")
    before = host.saved()
    monkeypatch.chdir(before.checkout)
    report(host)
    assert "Retry covered" in invoke("scope-check")
    assert "Keep one retry" in host.review.call_args.args[0].prompt
    assert "different task" in invoke("scope-check", "43", code=1)
    assert host.saved() == before and not host.mutations


@pytest.mark.parametrize("lost", ["create", "readback"])
def test_clickup_uses_verified_home_list_and_recovers_a_lost_response(
    host: Host,
    lost: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    change_base(
        host,
        ".wade.yml",
        test_delivery.CONFIG.replace(
            "name: markdown", "name: clickup, settings: {team_id: team, list_id: default}"
        ),
    )
    monkeypatch.setenv("CLICKUP_API_TOKEN", "fixture")
    task: dict[str, Any] = dict(
        id="a0",
        custom_id="PAY-142",
        team_id="team",
        list={"id": "actual"},
        name="Retry",
        status={"status": "open", "type": "open"},
    )
    created: list[dict[str, Any]] = []
    unavailable = [True] if lost == "readback" else []

    def get(client: HTTPClient, path: str, params: dict | None = None, **kwargs: object) -> dict:
        if path == "/api/v2/team/team/task":
            assert params and params["list_ids[]"] == "actual"
            return {"tasks": created}
        if path == "/api/v2/task/001Ab%2Fz":
            if unavailable:
                unavailable.pop()
                raise KeyError("temporary missing response")
            return created[0]
        assert path in ("/api/v2/task/PAY-142", "/api/v2/task/a0")
        return task

    def post(client: HTTPClient, path: str, json: dict) -> dict:
        assert path == "/api/v2/list/actual/task" and "parent" not in json
        created.append(
            {
                **task,
                "id": "001Ab/z",
                "custom_id": "PAY-211",
                "name": json["name"],
                "markdown_description": json["markdown_content"],
                "tags": [{"name": t} for t in json["tags"]],
            }
        )
        if lost == "create":
            raise TimeoutError("no response")
        return created[0]

    monkeypatch.setattr(HTTPClient, "get", get)
    monkeypatch.setattr(HTTPClient, "post", post)
    identity = run_check(host, "PAY-142")
    args = ("scope-check", "--create", identity)
    assert "list actual" in invoke(*args, "--preview")
    task["list"] = {"id": "moved"}
    assert "changed" in invoke(*args, code=1) and not created
    task["list"] = {}
    assert "Cannot verify" in invoke(*args, code=1) and not created
    task["list"] = {"id": "actual"}
    assert "Creation unconfirmed" in invoke(*args, code=1)
    (host.root / "retry.py").write_text("more work before checking the result\n")
    task["status"] = {"status": "closed", "type": "closed"}
    task["description"] = "Linked the follow-up"
    assert "001Ab/z" in invoke(*args) and len(created) == 1
    assert "Follow-up to clickup:a0" in created[0]["markdown_description"]
    assert "001Ab/z" in invoke(*args) and len(created) == 1


def test_github_follow_up_is_independent_and_scoped(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(host, ".wade.yml", test_delivery.CONFIG.replace("name: markdown", "name: github"))
    prefix = "https://github.com/example/test/issues/"
    tasks = {
        "42": {"number": 42, "title": "A retry", "body": "Retry once", "html_url": prefix + "42"}
    }

    def github_get(args: list[str], **kwargs: object) -> Mock:
        assert args[4].startswith("repos/example/test/issues/")
        return Mock(returncode=0, stdout=json.dumps(tasks[args[4].split("/")[-1]]))

    def create(
        repository: str, repository_id: str, title: str, body: str, parent_node: str | None
    ) -> str:
        assert (
            repository == "github.com/example/test"
            and repository_id == "repo"
            and parent_node is None
        )
        assert "43" not in tasks and "Follow-up to #42" in body
        tasks["43"] = {"number": 43, "title": title, "body": body, "html_url": prefix + "43"}
        return "43"

    monkeypatch.setattr(issues, "run", github_get)
    monkeypatch.setattr(github, "create_issue", create)
    monkeypatch.setattr(github, "issue_repository", Mock(return_value="repo"))
    identity = run_check(host, "42")
    args = ("scope-check", "--create", identity)
    host.prompt.return_value = False
    assert "Dismissed" in invoke(*args) and len(tasks) == 1
    host.prompt.return_value = True
    assert "Verified github task 43" in invoke(*args)
    assert tasks["42"]["body"] == "Retry once" and not host.mutations


def test_personal_registration_needs_no_init_or_delivery(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(host.root, "rm", ".wade.yml")
    git(host.root, "commit", "-m", "ordinary repo")
    git(host.root, "push", "origin", "HEAD:refs/heads/trunk")
    monkeypatch.setattr(registration, "confirm_action", lambda *_: True)
    invoke(
        "repo",
        "add",
        "--no-hooks",
        "--provider",
        "markdown",
        "--tasks-file",
        "ISSUES.md",
        "--as",
        "demo",
    )
    invoke("link", "42")
    assert "select with --tool" in invoke("scope-check", "--preview")
    run_check(host, "--repo", "demo", "--tool", "claude")
    assert (
        not (host.root / ".wade.yml").exists()
        and not (host.root / ".git/.wade/delivery/runs").exists()
    )


def test_no_external_edits_without_operator_and_no_unstructured_response(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as blocked:
        blocked.setattr(approval, "can_confirm", lambda: False)
        blocked.setattr(approval, "confirm_action", confirm_action)
        assert "--base integration" in invoke("scope-check", "42", code=1)
        assert not host.review.called
    assert "schema" in invoke("scope-check", "42", code=1)
    assert host.review.call_count == 1 and (host.root / "ISSUES.md").read_text() == TASKS
    host.prompt.return_value = False
    assert "Preview only" in invoke("scope-check", "42")
    assert host.review.call_count == 1


def test_respects_exclusions_and_approved_plan_in_a_large_real_diff(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(host, ".wade.yml", test_delivery.CONFIG + "exclude:\n  paths: ['secrets/**']\n")
    assert "reviewed" in invoke("plan", "--issue", "42", "--from", test_planning.file(host))
    (host.root / "secrets").mkdir()
    (host.root / "secrets/note").write_text("hidden-from-review")
    git(host.root, "add", "secrets")
    git(host.root, "commit", "-m", "local work")
    (host.root / "secrets/tmp").write_text("hidden-from-review")
    (host.root / "binary").write_bytes(b"binary-only" + b"x" * 70000 + b"\0" + b"x" * 70000)
    (host.root / "zzz").write_text("truncated" * 10000 + "tail")
    (host.root / "zzz-tests.py").write_text("unseen_test()\n")

    def inspect(request: api.AskRequest) -> api.AskResult:
        full = (request.readable_dirs[0] / "scope.diff").read_text()
        assert request.inspection_root == host.root
        assert "tail" in full and "unseen_test()" in full and "hidden-from-review" not in full
        assert "binary-only" not in full
        return host.review.return_value

    host.review.side_effect = inspect
    identity = run_check(host, "42")
    req = host.review.call_args.args[0]
    assert "secrets/" not in req.prompt and "hidden-from-review" not in req.prompt
    assert "Add a cap and a regression test." in req.prompt and "truncatedtruncated" in req.prompt
    assert not req.prompt.endswith("tail")
    assert "zzz-tests.py" in req.prompt and "unseen_test()" not in req.prompt
    assert "Partial evidence" in invoke("scope-check", "42")
    (host.root / "zzz").write_text("truncated" * 10000 + "new tail")
    assert "changed" in invoke("scope-check", "--create", identity, code=1)
    assert (host.root / "ISSUES.md").read_text() == TASKS


def test_filtered_diff_lists_each_child_of_a_replaced_file_once(host: Host) -> None:
    folder = host.root / "demo"
    folder.write_text("old file")
    git(host.root, "add", "demo")
    git(host.root, "commit", "-m", "starting point")
    folder.unlink()
    folder.mkdir()
    for i in range(130):
        (folder / f"task{i:03}").write_text(str(i))
    (host.root / "hidden").write_text("omitted")
    git(host.root, "add", "demo", "hidden")
    paths, patch, partial = visible_patch(
        host.root, ("--cached", "HEAD"), lambda name: name != "hidden"
    )
    assert partial and b"omitted" not in patch
    assert len(paths) == patch.count(b"diff --git ") == 131


def test_daily_withholds_earlier_suggestions_after_an_exclusion(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(host, "policy.md", test_requirements.DOCUMENT)
    test_requirements.link(host)
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    invoke("link", "42")
    identity = run_check(host)
    assert identity in invoke("status")
    invoke("repo", "add", "--as", "client", "--exclude", "policy.md")
    assert "Measure retries" not in invoke("today")
    assert "Measure retries" not in invoke("scope-check", "--preview")
    assert "changed" in invoke("scope-check", "--create", identity, code=1).lower()
    assert (host.root / "ISSUES.md").read_text().count("## #") == 2


def test_stale_dirty_files_do_not_resurface_a_saved_suggestion(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    invoke("link", "42")
    identity = run_check(host)
    assert identity in invoke("status")
    (host.root / "retry.py").write_text("now_with_metrics()\n")
    assert identity not in invoke("status")
    assert "Measure retries" not in invoke("today")
    host.review.assert_called_once()


def test_retry_when_no_write_landed_needs_fresh_confirmation(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = run_check(host, "42")
    args = ("scope-check", "--create", identity)
    with monkeypatch.context() as offline:
        offline.setattr(planned_tasks, "create_in", Mock(side_effect=OSError("not sent")))
        assert "unconfirmed" in invoke(*args, code=1)
    assert "Measure retries" not in (host.root / "ISSUES.md").read_text()
    host.prompt.return_value = False
    assert "tracker" in invoke(*args).lower()
    assert "retry" in host.prompt.call_args.args[0].lower()
    assert "Measure retries" not in (host.root / "ISSUES.md").read_text()
    host.prompt.return_value = True
    assert "Verified" in invoke(*args)
    assert "Already created" in invoke(*args)
    assert (host.root / "ISSUES.md").read_text().count("Measure retries") == 1


def test_a_new_comparison_does_not_reopen_a_created_follow_up(host: Host) -> None:
    identity = run_check(host, "42")
    assert "Verified" in invoke("scope-check", "--create", identity)
    (host.root / "retry.py").write_text("bounded_call(after=1)\n")
    report(host, {**FOLLOW, "evidence": "No metric in the new version."})
    text = invoke("scope-check", "42")
    assert "--create" not in text and host.review.call_count == 2
    assert (host.root / "ISSUES.md").read_text().count("Measure retries") == 1


def test_preview_never_waits_for_the_controller_or_a_scope_checkout_lock(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = run_check(host, "42")
    monkeypatch.setattr(
        "wade.services.scope_check.file_lock", Mock(side_effect=AssertionError("pending prompt"))
    )
    assert identity in invoke("scope-check", "42", "--json")
    assert FOLLOW["title"] in invoke("scope-check", "--create", identity, "--preview")
    assert host.prompt.call_count == 1 and host.review.call_count == 1


def test_changes_in_a_large_untracked_set_invalidate_the_comparison(host: Host) -> None:
    files = host.root / "sample"
    files.mkdir()
    for n in range(135):
        (files / f"part-{n:03}.txt").write_text("record")
    identity = run_check(host, "42")
    result = json.loads(invoke("scope-check", "42", "--json"))
    assert "sample/part-134.txt" in result["paths"] and len(result["paths"]) >= 135
    (files / "part-134.txt").write_text("new data")
    assert "changed" in invoke("scope-check", "--create", identity, code=1)
    assert (host.root / "ISSUES.md").read_text() == TASKS


def test_follow_up_and_status_move_are_presented_with_their_own_commands(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(
        host,
        ".wade.yml",
        test_delivery.CONFIG.replace(
            "name: markdown", "name: clickup, settings: {team_id: team, list_id: actual}"
        ),
    )
    monkeypatch.setenv("CLICKUP_API_TOKEN", "fixture")
    task = dict(
        id="a0",
        custom_id="PAY-142",
        team_id="team",
        list={"id": "actual"},
        name="Retry",
        status={"status": "To Do", "type": "open"},
        assignees=[{"id": 1}],
    )

    def get(client: HTTPClient, path: str, **kwargs: object) -> dict:
        if path == "/api/v2/user":
            return {"user": {"id": 1}}
        if path == "/api/v2/list/actual/task":
            return {"tasks": [task]}
        assert path in ("/api/v2/task/PAY-142", "/api/v2/task/a0")
        return task

    monkeypatch.setattr(HTTPClient, "get", get)
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    invoke("link", "PAY-142")
    identity = run_check(host)
    for view in ("today", "next", "status"):
        output = invoke(view)
        assert "wade task update PAY-142" in output and "--create " + identity in output
        assert output.index("Measure retries") < output.index("--create " + identity)
    assert not host.mutations


def test_pending_prompt_does_not_stall_other_terminals(host: Host) -> None:
    identity = run_check(host, "42")
    place = snapshot(host.root).checkout
    path = place.common_dir / ".wade/delivery/scope-checks" / associations.filename(place)
    with file_lock(path):
        assert identity in invoke("scope-check", "42", "--preview")
        for args in (
            ("42",),
            ("--dismiss", identity),
            ("--snooze", identity),
            ("--create", identity),
        ):
            assert "in progress" in invoke("scope-check", *args, code=1)
    assert "Would dismiss" in invoke("scope-check", "--dismiss", identity, "--preview")
    assert identity in invoke("scope-check", "42")
    assert "Dismissed" in invoke("scope-check", "--dismiss", identity)
    assert (host.root / "ISSUES.md").read_text() == TASKS
    host.review.assert_called_once()
