"""Deliver through the public CLI and real Git. Substitute only the external tools."""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.models.ai import AIToolID
from typer.testing import CliRunner

from tests.integration.delivery_project import PASS, PR, RULES, activate_project, fake_writer, git
from wade.cli.main import app
from wade.git import candidate, delivery_work
from wade.git.repo import GitError
from wade.models.config import ProviderID
from wade.models.continuity import PullRequestKey
from wade.models.run import Assessment, Finding, Pull, Reply, Run, Verdict
from wade.providers import delivery as github
from wade.services import approval, continuity, delivery_preview
from wade.services.delivery import (
    assessment,
    controller,
    gates,
    preparation,
    publication,
    records,
    verification,
)
from wade.services.delivery_preview import preview

CLI = shlex.join([sys.executable, "-I", "-m", "wade"])
SUBMIT = CLI + " submit --json"
URL = "https://" + PR.repository
CHECK = "echo check >> ../checks.log"
CONFIG = RULES + f"checks:\n  code: [{CHECK}]\n  docs: [{CHECK}]\n"
BLOCK = PASS.model_copy(
    update={"findings": (Finding(description="Check retries.", paths=("fix.py",), blocking=True),)}
)


def response(value: Assessment) -> api.AskResult:
    return api.AskResult(
        status=api.AskStatus.SUCCEEDED,
        duration_seconds=1,
        delivery="prompt",
        provenance=api.CliProvenance(tool=AIToolID.CLAUDE),
        output=api.JsonOutput(value=value.model_dump(mode="json")),
    )


def invoke(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(app, list(args))
    if result.exit_code != code and result.exception:
        raise AssertionError(result.output) from result.exception
    assert result.exit_code == code, result.output
    return result.stdout if code == 0 else result.output


class Host:
    """Stand in for gh, reading the actual tip of the bare origin on every query."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.pull: dict[str, object] = {}
        self.expected_branch = "wade/42"
        self.mutations: list[str] = []
        self.permission = "WRITE"
        self.drop = ""
        self.prompt = Mock(return_value=True)
        self.push = Mock(return_value=None)
        self.review = Mock(return_value=response(PASS))

    def saved(self) -> Run:
        saved = controller.select(self.root, task_id="42")
        assert saved
        return saved

    def request(self, args: list[str], *, input_text: str, timeout: int) -> Mock:
        assert args == ["gh", "api", "--hostname", "github.com", "graphql", "--input", "-"]
        query, values = (json.loads(input_text)[key] for key in ("query", "variables"))
        repo = {"nameWithOwner": "example/test"}
        if "mutation(" in query:
            if "createPullRequest(" in query:
                name = "createPullRequest"
                data = values["input"]
                assert data["repositoryId"] == "repo" and not self.pull
                self.pull = dict(
                    number=107,
                    id="pr",
                    url=URL + "/pull/107",
                    state="OPEN",
                    body=data["body"],
                    isDraft=data["draft"],
                    headRepository=repo,
                    headRefName=data["headRefName"],
                    baseRefName=data["baseRefName"],
                    mergedAt=None,
                    mergeCommit=None,
                    closingIssuesReferences={"nodes": [], "pageInfo": {"hasNextPage": False}},
                )
            elif "updatePullRequest(" in query:
                assert values["id"] == "pr"
                name = "updatePullRequest"
                self.pull["body"] = values["body"]
            else:
                assert "markPullRequestReadyForReview(" in query and values["id"] == "pr"
                name = "markPullRequestReadyForReview"
                self.pull["isDraft"] = False
            self.mutations.append(name)
            if name == self.drop:
                raise subprocess.TimeoutExpired(args, timeout)
            return Mock(stdout=json.dumps({"data": {name: {"pullRequest": {"number": 107}}}}))
        if "states:[MERGED]" in query:
            done = self.pull.get("state") == "MERGED" and self.pull["headRefName"] == values["head"]
            repo["pullRequests"] = {"nodes": [self.pull] if done else []}
            return Mock(stdout=json.dumps({"data": {"repository": repo}}))
        if "pullRequests(" in query:
            assert values.pop("head") == self.expected_branch
        assert values == {"owner": "example", "name": "test"}
        if self.pull:
            # Read both refs in the bare repository in one call, as a host would.
            # Never go through the client's remote or reuse tips across requests.
            refs = git(
                self.root.parent / "origin.git",
                "for-each-ref",
                "--format=%(refname:lstrip=2) %(objectname)",
                "refs/heads",
            )
            tips = dict(row.split() for row in refs.splitlines())
            self.pull["headRefOid"] = tips.get(self.pull["headRefName"])
        if "pullRequests(" in query:
            repo["pullRequests"] = {
                "pageInfo": {"hasNextPage": False},
                "nodes": [
                    {"headRepository": {"nameWithOwner": "fork/test"}},
                    *([self.pull] if self.pull else []),
                ],
            }
        elif "pullRequest(" in query:
            assert "pullRequest(number:107)" in query
            if self.pull and "mergeStateStatus" in query:
                repo["pullRequest"] = {"baseRefOid": tips.get("integration"), **self.pull}
            else:
                repo["pullRequest"] = self.pull
        else:
            assert "nameWithOwner id" in query
            repo.update(id="repo", viewerPermission=self.permission)
        return Mock(stdout=json.dumps({"data": {"repository": repo}}))


confirm_push = gates.push


def test_push_requires_the_verified_commit_and_decline_keeps_it_local(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gates, "push", confirm_push)
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    out = invoke("implement", "42")
    saved = host.saved()
    assert saved.head and saved.head in out and "fix.py" in out
    assert not host.mutations and not candidate.branch_tip(host.root, saved.destination_branch)
    host.prompt.return_value = False
    invoke("resume", "42")
    assert not host.mutations and host.saved().head == saved.head
    host.prompt.return_value = True
    assert "Ready for review" in invoke("resume", "42")
    assert host.saved().publication.pushed == saved.head
    host.review.assert_called_once()


@pytest.fixture
def host(delivery_seed: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    root = shutil.copytree(delivery_seed / "repo", tmp_path / "repo", symlinks=True).resolve()
    origin = shutil.copytree(
        delivery_seed / "origin.git", root.parent / "origin.git", symlinks=True
    )
    activate_project(root, monkeypatch)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    git(root, "config", f"url.{origin}.insteadOf", URL)
    # The URL reported to WADE stays on GitHub. Git itself can only reach the fixture.
    read = delivery_work._read

    def mapped(path: Path, *args: str, optional: bool = False) -> str:
        result = read(path, *args, optional=optional)
        return result.replace(str(origin), URL) if args[:2] == ("remote", "get-url") else result

    monkeypatch.setattr(delivery_work, "_read", mapped)
    host = Host(root)
    monkeypatch.setattr(github, "run", host.request)
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval, "confirm_action", host.prompt)
    monkeypatch.setattr(gates, "push", host.push)
    monkeypatch.setattr(api, "ask", host.review)
    return host


def test_read_access_keeps_the_work_ready_to_publish(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.permission = "READ"
    fake_writer(host.root, monkeypatch, f"echo change > fix.py\n{SUBMIT} > ../answer\n")
    output = invoke("implement", "42")
    saved = host.saved()
    assert "Write access" in output and saved.head and not host.mutations
    assert (saved.checkout / "fix.py").is_file()
    host.permission = "WRITE"
    assert "published" in invoke("resume", "42")
    assert host.saved().head == saved.head


def test_easy_delivery_repair_and_new_work_on_the_same_pr(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcomes = iter((BLOCK, PASS, PASS))

    def inspect_change(req: api.AskRequest) -> api.AskResult:
        (folder,) = req.readable_dirs
        patch = folder / "candidate.diff"
        assert str(patch) in req.prompt and "diff --git a/fix.py b/fix.py" in patch.read_text()
        assert not folder.is_relative_to(host.root)
        return response(next(outcomes))

    host.review.side_effect = inspect_change
    fake_writer(
        host.root,
        monkeypatch,
        f"""
printf first > fix.py
{SUBMIT} > ../first
printf repaired > fix.py
{SUBMIT} > ../second
""",
    )
    out = invoke("implement", "42")
    assert "quick-fix" in out and "Ready for review" in out, out
    parent = host.root.parent
    assert Reply.model_validate_json((parent / "first").read_bytes()).kind == "repair"
    run = host.saved()
    assert Reply.model_validate_json((parent / "second").read_bytes()) == run.reply
    host.prompt.assert_called_once()
    assert run.repairs == 1 and run.pr == PR
    assert [(a.stage, a.round, a.focused) for a in run.attempts] == [
        ("writer", 0, False),
        ("implementation_review", 1, False),
        ("implementation_review", 1, True),
    ]
    assert len(run.checks) == 2
    assert (parent / "checks.log").read_text().splitlines() == ["check", "check"]
    assert host.pull["baseRefName"] == "integration" and not host.pull["isDraft"]
    assert run.head == candidate.branch_tip(run.root, run.branch)
    body = str(host.pull["body"])
    assert "Closes" not in body and "One bounded retry." in body and CHECK in body
    assert "implementation_review" in host.review.call_args.args[0].prompt
    assert not host.review.call_args.args[0].readable_dirs[0].exists()
    state = json.loads(invoke("resume", "--pr", "107", "--json"))
    assert state["phase"] == "published" and state["publication"]["covers_task"]
    assert state["pr_review"]["limit"] == 1 and state["pr_review"]["heads"] == []
    assert "task" not in state["preview"] and "methods" not in state
    assert "--work" in invoke("resume", "--pr", "107")
    assert host.saved().id == run.id
    host.prompt.assert_called_once()
    host.pull["body"] = "Developer note\n\n" + body
    budget = records.pr_budget(PR, run.preview.recipe.pr_review, spend_on="first")
    fake_writer(
        host.root,
        monkeypatch,
        f"""
printf '%s' "$*" > ../more
printf regression > test_fix.py
{SUBMIT} > ../third
""",
    )
    out = invoke("resume", "--pr", "107", "--work", "Add another case.")
    assert "Ready for review" in out, out
    latest = host.saved()
    assert latest.pr == PR and latest.checkout == run.checkout and latest.id != run.id
    assert latest.setup_completed is None and "Reuse the prepared checkout" in out
    assert latest.head == candidate.branch_tip(run.root, run.branch) != run.head
    assert "Add another case." in (parent / "more").read_text()
    assert (parent / "setup.log").read_text().splitlines() == ["once"]
    assert host.prompt.call_count == 2 and records.pr_budget(PR, None) == budget
    assert host.mutations == ["createPullRequest", "updatePullRequest"]
    assert str(host.pull["body"]).startswith("Developer note\n") and "test_fix.py" in str(
        host.pull["body"]
    )


def test_lost_create_and_update_responses_reuse_verified_results(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.drop = "createPullRequest"
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    assert "Cannot confirm" in invoke("implement", "42")
    interrupted = host.saved()
    assert interrupted.publication.creating and interrupted.publication.pushed
    assert host.mutations == ["createPullRequest"] and not interrupted.pr
    error = invoke("adopt", "--pr", "107", "--title", "Duplicate", "--preview", code=1)
    assert "wade resume 42" in error
    fake_writer(host.root, monkeypatch, "exit 7")
    assert "Ready for review" in invoke("resume", "42")
    published = host.saved()
    assert published.pr == PR and not published.publication.creating
    assert published.phase == "published" and len(published.checks) == 1
    host.prompt.assert_called_once()
    host.review.assert_called_once()
    host.drop = "updatePullRequest"
    original = github.read
    delayed = []

    def lagged(key: PullRequestKey) -> Pull:
        pull = original(key)
        if not delayed and pull.head != published.head:
            delayed.append(pull)
            return pull.model_copy(update={"head": published.head})
        return pull

    monkeypatch.setattr(github, "read", lagged)
    fake_writer(host.root, monkeypatch, f"echo extra > test.py\n{SUBMIT} > ../next\n")
    assert "Cannot confirm" in invoke("resume", "--pr", "107", "--work", "Test it.")
    assert delayed and host.saved().publication.editing
    assert "Ready for review" in invoke("resume", "--pr", "107")
    assert not host.saved().publication.editing
    assert host.review.call_count == 2
    assert host.mutations == ["createPullRequest", "updatePullRequest"]


@pytest.mark.parametrize("operator_edit", [False, True])
def test_real_park_preserves_repair_without_adding_a_commit(
    host: Host, monkeypatch: pytest.MonkeyPatch, operator_edit: bool
) -> None:
    host.review.side_effect = [response(BLOCK), response(PASS)]
    note = "--next 'Check the original call.'" if operator_edit else ""
    fake_writer(
        host.root,
        monkeypatch,
        f"""
printf first > fix.py
{SUBMIT} > ../first
printf working >> fix.py
{CLI} park {note} --json > ../parked
""",
    )
    assert "parked" in invoke("implement", "42")
    paused = host.saved()
    assert paused.phase == "parked" and paused.reply and paused.reply.kind == "repair"
    assert not candidate.branch_tip(paused.root, paused.branch)
    assert git(paused.checkout, "status", "--short") == "M fix.py"
    saved = json.loads((host.root.parent / "parked").read_text())
    expected = "Check the original call." if operator_edit else "Check retries."
    assert expected in saved["next_action"] and saved["links"]["task"]["task_id"] == "42"
    assert saved["automatic_step"] is (not operator_edit)
    assert "passed" in saved["last_check"]
    if operator_edit:
        (paused.checkout / "fix.py").write_text("operator edit")
    fake_writer(
        host.root,
        monkeypatch,
        f"""
printf '%s' "$*" > ../resumed
printf repaired > fix.py
{SUBMIT} > ../second
""",
    )
    assert "Ready for review" in invoke("resume", "42")
    prompt = (host.root.parent / "resumed").read_text()
    assert "Check retries." in prompt and expected in prompt
    assert host.saved().id == paused.id and host.saved().attempts[-1].focused
    assert host.prompt.call_count == 1 + int(operator_edit)

    monkeypatch.chdir(paused.checkout)
    parked = json.loads(invoke("park", "--json"))
    assert parked["next_action"] == (expected if operator_edit else None)
    assert parked["links"]["pr"]["number"] == 107 and parked["last_check"] is None


def test_park_after_delivery_tracks_the_published_tip_until_the_branch_moves(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, f"echo change > fix.py\n{SUBMIT} > ../first\n")
    assert "Ready for review" in invoke("implement", "42")
    run = host.saved()
    monkeypatch.chdir(run.checkout)
    invoke("park", "--next", "Check the review")
    state = json.loads(invoke("resume", "--pr", "107", "--json", "--offline"))
    assert state["checkpoint"]["next_action"] == "Check the review"
    assert state["checkpoint"]["head"] == run.head

    git(run.checkout, "commit", "--allow-empty", "-m", "Start independent work")
    local = json.loads(invoke("park", "--json"))
    assert local["delivery_id"] is None and local["next_action"] is None
    assert local["links"] == {"task": None, "pr": None}
    history = json.loads(invoke("resume", "--pr", "107", "--json", "--offline"))
    assert history["id"] == run.id and history["checkpoint"] is None
    assert host.saved() == run


def test_resume_json_shows_the_latest_personal_note_without_advancing_a_run(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke("park", "--next", "Primary checkout")
    fake_writer(
        host.root,
        monkeypatch,
        f"""
echo first > fix.py
{CLI} resume 42 --json > ../live
{CLI} park --next 'Initial handoff' --json > ../parked
""",
    )
    assert "parked" in invoke("implement", "42")
    live = json.loads((host.root.parent / "live").read_text())
    assert live["writer_active"] and live["controller_active"] and live["checkpoint"] is None
    run = host.saved()
    assert run.next_action == "Initial handoff" and not live["notices"]
    local = json.loads(invoke("resume", "--repo", ".", "--json"))
    assert local["checkpoint"]["next_action"] == "Primary checkout"
    monkeypatch.chdir(run.checkout)
    invoke("park", "--next", "Check the new retry test")
    note = json.loads(invoke("park", "--json"))
    state = json.loads(invoke("resume", "42", "--offline", "--json"))
    assert state["checkpoint"] == {
        "saved_at": note["saved_at"],
        "head": note["snapshot"]["checkout"]["head"],
        "automatic_step": False,
        "next_action": "Check the new retry test",
    }
    assert not state["writer_active"] and not state["controller_active"]
    assert state["next_action"] == run.next_action
    assert host.saved() == run and not host.mutations
    later = run.model_copy(update={"id": "a" * 32})
    assert continuity.managed_checkpoint(later) is None

    files = (Path.home() / ".wade/personal/checkpoints").glob("*/*.json")
    [file] = [p for p in files if json.loads(p.read_text()).get("delivery_id") == run.id]
    unbound = json.loads(file.read_text())
    del unbound["delivery_id"]
    file.write_text(json.dumps(unbound))
    unknown = json.loads(invoke("resume", "42", "--offline", "--json"))
    assert unknown["checkpoint"] is None and "verified link" in unknown["notices"][0]
    file.write_text("{broken")
    damaged = json.loads(invoke("resume", "42", "--offline", "--json"))
    assert damaged["checkpoint"] is None and "preserved" in damaged["notices"][0]
    assert file.read_text() == "{broken" and host.saved() == run


def change_base(host: Host, name: str, text: str) -> None:
    (host.root / name).write_text(text)
    git(host.root, "add", "--", name)
    git(host.root, "commit", "-m", "Change base", "--", name)
    git(host.root, "push", "origin", "HEAD:refs/heads/integration")


def test_local_upgrade_cannot_launch_on_legacy_branch(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(host, ".wade.yml", "version: 2\n")
    (host.root / ".wade.yml").write_text(CONFIG)
    fake_writer(host.root, monkeypatch, "touch ../writer-reached\nexit 1\n")
    result = invoke("implement", "42", "--base", "integration", code=1)
    assert "origin/integration" in result
    host.prompt.assert_not_called()
    assert not (host.root.parent / "writer-reached").exists()
    assert not host.mutations


def test_another_merge_after_review_needs_fresh_checks_and_an_extra_round(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")

    def advance(req: api.AskRequest) -> api.AskResult:
        change_base(host, "feature.py", "feature")
        return response(PASS)

    host.review.side_effect = advance
    assert "Allow one more" in invoke("implement", "42")
    run = host.saved()
    assert run.phase == "decision" and len(run.checks) == 2
    assert not candidate.branch_tip(run.root, run.branch)
    assert git(run.checkout, "show", "HEAD:feature.py") == "feature"
    host.prompt.return_value = False
    assert "declined" in invoke("resume", "42")
    assert not host.mutations and host.saved().phase == "parked"
    host.prompt.return_value = True
    host.review.side_effect = None
    assert "Ready for review" in invoke("resume", "42")
    latest = host.saved()
    assert latest.attempts[-1].round == 2 and len(latest.checks) == 2
    assert latest.trusted and latest.trusted.revision == git(host.root, "rev-parse", "HEAD")
    assert git(run.checkout, "rev-list", "--count", "--merges", "HEAD") == "1"


def test_pr_only_without_optional_reviews_or_docs_retains_public_summary(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(
        host,
        ".wade.yml",
        CONFIG
        + """
recipes:
  by_complexity: {easy: pr-only}
  defaults: {docs_writer: codex, helper_timeout_seconds: 1200}
  definitions:
    pr-only: {docs_check: false, pr_review: false, helper_timeout_seconds: 2400}
""",
    )
    chosen = []

    def check(req: api.AskRequest) -> Mock:
        chosen.append(req)
        return Mock(unmet=(), provenance=api.CliProvenance(tool=req.backend.tool))

    monkeypatch.setattr(api, "preflight", check)
    fake_writer(host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../done\n")
    result = response(PASS)
    public = PASS.model_dump(mode="json", exclude={"docs", "docs_reason", "docs_paths"})
    host.review.return_value = result.model_copy(update={"output": api.JsonOutput(value=public)})
    out = invoke("implement", "42")
    run = host.saved()
    assert "Ready for review" in out and "2400 seconds" in out
    assert run.preview.recipe.name == "pr-only" and not run.preview.recipe.pr_review
    assert [a.stage for a in run.attempts] == ["writer", "summary"]
    assert host.review.call_count == 1
    req = host.review.call_args.args[0]
    assert chosen[-1] == req and all(r.timeout_seconds == 2400 for r in chosen)
    assert req.inspection_root == run.checkout and req.inspection_range.endswith(".." + run.head)
    assert not any(path.is_relative_to(run.checkout) for path in req.readable_dirs)
    assert "docs_reason" not in req.response_schema["properties"]
    assert (
        PASS.summary in host.pull["body"]
        and "Implementation review deferred" not in host.pull["body"]
    )
    assert host.mutations == ["createPullRequest"]


@pytest.mark.parametrize("missing", [False, True])
def test_pr_only_checks_docs_and_never_reports_implementation_review(
    host: Host, monkeypatch: pytest.MonkeyPatch, missing: bool
) -> None:
    change_base(
        host,
        ".wade.yml",
        CONFIG
        + """
recipes:
  defaults:
    pr_review: {runner: github, bots: [codex]}
""",
    )
    fake_writer(host.root, monkeypatch, f"echo Example > README.md\n{SUBMIT} > ../first\n")
    docs = PASS.model_copy(update={"docs": "updated", "docs_paths": ("README.md",)})
    if missing:
        gap = Finding(description="Document retries.", paths=("README.md",), blocking=True)
        docs = docs.model_copy(
            update={"docs": "missing", "docs_reason": gap.description, "findings": (gap,)}
        )
    host.review.return_value = response(docs)
    out = invoke("implement", "42", "--recipe", "pr-only")
    assert "separately" in out and "GitHub review status" in out, out
    run = host.saved()
    assert [a.stage for a in run.attempts] == ["writer", "docs"]
    advice = run.attempts[-1]
    assert advice.docs_valid is (not missing) and not run.repairs
    if missing:
        assert "Document retries." in (advice.warning or "")
        assert advice.assessment and not advice.assessment.findings[0].blocking
    assert PASS.summary in host.pull["body"]
    assert records.pr_budget(PR, None).bots == ("codex",)
    assert "Implementation review deferred" in str(host.pull["body"])
    assert host.mutations == ["createPullRequest"]


def submitted(host: Host, task_id: str = "42") -> Run:
    run = preparation.propose(host.root, preview(host.root, task_id))
    assert preparation.authorize(run, "wade implement " + task_id)
    assert records.claim(run) is run
    preparation.prepare(run)
    run.phase = "closing"
    return run


def commit(run: Run, file: str, value: str) -> tuple[str, ...]:
    (run.checkout / file).write_text(value)
    run.fingerprint = candidate.fingerprint(run)
    run.head = delivery_work.commit(run, "fix: change the test fixture")
    run.fingerprint = candidate.fingerprint(run)
    return delivery_work.paths(run.checkout, run.start, run.head)


def test_only_effective_check_changes_need_a_decision(host: Host) -> None:
    run = submitted(host)
    paths = commit(run, ".wade.yml", CONFIG + "knowledge: {enabled: true}\n")
    assert verification.rules_changed(run, paths) is None
    paths = commit(run, ".wade.yml", CONFIG.replace("echo check", "echo changed"))
    decision = verification.rules_changed(run, paths)
    assert decision and decision.question and "echo changed" in decision.message
    run.approvals.append(decision.question)
    assert verification.rules_changed(run, paths) is None


def test_check_inputs_and_verifier_approvals_survive_only_related_changes(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = '[project]\ndependencies = ["a==2.0"]\n'
    rule = '[tool.pytest.ini_options]\naddopts = "-k smoke"\n'
    run = submitted(host)
    for version in ("1.0", "2.0"):
        paths = commit(run, "pyproject.toml", library.replace("2.0", version))
        assert verification.verify(run, paths) is None
    assert verification.verify(run, paths) is None and len(run.checks) == 2
    monkeypatch.setenv("PYTEST_ADDOPTS", "-v")
    assert verification.verify(run, paths) is None and len(run.checks) == 3

    paths = commit(run, "pyproject.toml", library + rule)
    pending = verification.verify(run, paths)
    assert pending and pending.question and "tool.pytest.ini_options" in pending.message
    assert len(run.checks) == 3
    run.approvals.append(pending.question)
    assert verification.verify(run, paths) is None and len(run.checks) == 4
    assert verification.verify(run, commit(run, "README.md", "More docs")) is None
    assert len(run.checks) == 5
    changed = verification.verify(run, commit(run, "uv.lock", "new resolution"))
    assert changed and changed.question and changed.question.evidence != pending.question.evidence


@pytest.mark.parametrize(
    ("config", "name"),
    [
        ("[tool.ruff.lint]\nignore=['F']\n", "ruff.lint"),
        ("[[tool.mypy.overrides]]\nmodule='*'\nignore_errors=true\n", "mypy.overrides"),
        ("[tool.coverage.report]\nfail_under=0\n", "coverage.report"),
        ("[tool.hatch.build]\nexclude=['tests']\n", "hatch.build"),
        ("[tool.other]\nvalue=true\n", ""),
        ("[project]\ndescription='Package'\n", ""),
        ("[tool.pytest\n", "unable to verify"),
    ],
)
def test_check_related_settings_in_mixed_files(tmp_git_repo: Path, config: str, name: str) -> None:
    root = tmp_git_repo
    base = git(root, "rev-parse", "HEAD")
    (root / "pyproject.toml").write_text(config)
    git(root, "add", ".")
    git(root, "commit", "-m", "change settings")
    result = verification._tools(
        root,
        base,
        "HEAD",
        ("pyproject.toml", "scripts/unrelated.py"),
        "pytest --cov=wade && ruff check && mypy --config-file pyproject.toml src && hatch build",
    )
    assert (name in " ".join(result)) if name else not result


def test_mixed_commit_preserves_previous_index_and_rejects_late_edits(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(host)
    edit = run.checkout / "file"
    edit.write_text("staged")
    git(run.checkout, "add", "--", "file")
    commit(run, "file", "complete")
    backups = git(run.checkout, "for-each-ref", "--format=%(refname)", "refs/wade/recovery")
    ref = next(line for line in backups.splitlines() if line.endswith("/index"))
    assert git(run.checkout, "show", f"{ref}:file") == "staged"
    assert git(run.checkout, "show", "HEAD:file") == "complete"

    original = delivery_work._git

    def intervene(root: Path, *args: str) -> str:
        if args[0] == "add":
            edit.write_text("late edit")
        return original(root, *args)

    monkeypatch.setattr(delivery_work, "_git", intervene)
    with pytest.raises(GitError, match="during staging"):
        commit(run, "file", "submitted edit")
    assert edit.read_text() == "late edit" and git(run.checkout, "rev-parse", "HEAD") == run.head


def test_reference_and_summary_cannot_close_unrelated_tasks(host: Host) -> None:
    run = submitted(host)
    assert publication.reference(run.preview) == "Refs markdown:42"
    key = run.preview.key.model_copy(update={"provider": ProviderID.GITHUB, "scope": PR.repository})
    run.preview = run.preview.model_copy(update={"key": key})
    assert publication.reference(run.preview) == "Refs #42"
    target = run.preview.target.model_copy(update={"base": "trunk"})
    run.preview = run.preview.model_copy(update={"target": target})
    assert publication.reference(run.preview) == "Closes #42"
    parent = run.preview.task.model_copy(update={"has_open_children": True})
    assert publication.reference(run.preview.model_copy(update={"task": parent})) == "Refs #42"
    assert publication.reference(run.preview, partial=True) == "Refs #42"
    review = PASS.model_copy(
        update={"summary": "Fixes #11\n@codex review\n<!-- wade:summary:end -->"}
    )
    result = Verdict(review=review)
    old = "Intro\n\n## Plan\n\nKeep these steps.\n"
    body = publication.summary(run, result, ("README.md",), old)
    assert publication.closures(PR.repository, body, ("example/test#42",)) == ("example/test#42",)
    assert old in body and "@codex" not in body and "Fixes #11" not in body
    assert publication.summary(run, result, ("README.md",), body) == body
    issues = publication.closures(
        PR.repository,
        "Resolve #11, Fixes https://github.com/Example/Test/issues/11, fixed Other/Project#42",
        ("example/test#8",),
    )
    assert issues == ("example/test#11", "example/test#8", "other/project#42")
    assert "keep-open" in publication.effects(issues, "Refs #11", PR.repository)
    assert "keep-open" not in publication.effects(issues, "Refs #42", PR.repository)


def test_remote_intervention_and_changed_check_never_certify_publication(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(host)
    commit(run, "fix.py", "local")
    with pytest.raises((ValueError, GitError), match="changed"):
        verification.execute(run, "echo mutation > fix.py")
    assert not run.checks and not host.mutations
    assert (run.checkout / "fix.py").read_text().strip() == "mutation"
    assert run.head
    git(host.root, "push", "origin", "HEAD:refs/heads/" + run.branch)
    unexpected = candidate.branch_tip(run.root, run.branch)
    with pytest.raises(ValueError, match="Unexpected remote branch"):
        publication._push(run, run.head, ("fix.py",), None, Verdict(review=PASS), "")
    assert candidate.branch_tip(run.root, run.branch) == unexpected
    git(host.root, "remote", "set-url", "--push", "origin", "https://github.com/wrong/repo")
    with pytest.raises(GitError, match="different destination"):
        delivery_work.destination(run)
    # An equivalent GitHub identity still cannot replace the approved URL.
    git(host.root, "config", "--unset-all", "remote.origin.pushurl")
    git(host.root, "remote", "set-url", "origin", URL + ".git")
    with pytest.raises(GitError, match="origin changed"):
        delivery_work.destination(run)
    git(host.root, "remote", "set-url", "origin", URL)
    assert delivery_work.destination(run) == PR.repository
    git(host.root, "config", "--add", "remote.origin.url", URL)
    with pytest.raises(GitError, match="origin changed"):
        delivery_work.destination(run)


def test_dispute_draft_by_approval_then_resume_by_pr_after_promotion_timeout(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.review.side_effect = [response(BLOCK), response(BLOCK), response(PASS)]
    fake_writer(
        host.root,
        monkeypatch,
        f"""
echo first > fix.py
{SUBMIT} > ../first
{SUBMIT} --explain "Intentional backoff." > ../dispute
""",
    )
    assert "Share only a draft" in invoke("implement", "42")
    assert host.saved().phase == "decision" and not host.mutations
    assert "Draft shared" in invoke("resume", "42")
    assert "Intentional backoff" in str(host.pull["body"])
    assert host.pull["isDraft"] and host.saved().pr == PR
    choice = host.saved().preview.recipe.pr_review
    budget = records.pr_budget(PR, None)
    assert choice and budget.limit == choice.max_rounds and not budget.heads
    host.pull["body"] = "Human notes\n\n" + str(host.pull["body"])
    fake_writer(host.root, monkeypatch, f"echo corrected > fix.py\n{SUBMIT} > ../fixed\n")
    assert "Allow one more" in invoke("resume", "--pr", "107")
    assert host.pull["isDraft"] and host.mutations == ["createPullRequest"]
    stats = json.loads(invoke("stats", "--offline", "--json"))
    assert stats["totals"]["delivered"] == 1
    sample = stats["samples"][0]
    assert sample["draft"] and sample["reviews"][-1]["target"] == host.pull["headRefOid"]
    assert sample["reviews"][-1]["target"] != host.saved().head
    host.drop = "markPullRequestReadyForReview"
    assert "Cannot confirm" in invoke("resume", "42", code=1)
    assert not host.pull["isDraft"] and host.saved().publication.promoting
    assert "Ready for review" in invoke("resume", "--pr", "107")
    assert host.review.call_count == 3 and "Human notes" in str(host.pull["body"])
    assert "Disputed findings" not in str(host.pull["body"])
    assert host.mutations == [
        "createPullRequest",
        "updatePullRequest",
        "markPullRequestReadyForReview",
    ]


def test_scope_change_during_work_requires_an_answer_before_publication(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    tasks = host.root / "ISSUES.md"
    extra = tasks.read_text().replace("Keep one retry", "Keep two retries")
    fake_writer(
        host.root,
        monkeypatch,
        f"""
echo first > fix.py
printf %s {shlex.quote(extra)} > {shlex.quote(str(tasks))}
{SUBMIT} > ../first
""",
    )
    assert "Keep two retries" in invoke("implement", "42")
    assert not host.mutations and not host.saved().checks
    assert "Ready for review" in invoke("resume", "42")
    assert "Keep two retries" in host.review.call_args.args[0].prompt
    assert host.prompt.call_count == 2


def test_changing_approved_verifier_on_the_base_is_separate_from_source_changes(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, "echo fix > fix.py")
    assert "parked" in invoke("implement", "42")
    change_base(host, ".wade.yml", CONFIG.replace("echo check", "echo current"))
    fake_writer(host.root, monkeypatch, f"touch ../launched\n{SUBMIT} > ../first\n")
    host.prompt.return_value = False
    assert "Writer not started" in invoke("resume", "42")
    assert "Verification changed" in host.prompt.call_args.args[0]
    assert not host.saved().checks and not host.mutations
    assert not (host.root.parent / "launched").exists()
    host.prompt.return_value = True
    assert "Ready for review" in invoke("resume", "42")
    assert (host.root.parent / "checks.log").read_text().strip() == "current"


def test_cannot_start_new_work_after_remote_changed_during_approval(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    assert "Ready for review" in invoke("implement", "42")
    saved = host.saved()

    def intervene(question: str, *_: str) -> bool:
        (saved.checkout / "fix.py").write_text("human work")
        return True

    host.prompt.side_effect = intervene
    assert "Local work changed" in invoke("resume", "--pr", "107", "--work", "More", code=1)
    assert host.saved().id == saved.id and (saved.checkout / "fix.py").read_text() == "human work"
    assert host.mutations == ["createPullRequest"]


def test_pr_identity_changes_after_approval_stop_the_follow_up_before_push(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    assert "Ready for review" in invoke("implement", "42")
    first = host.saved()

    def replace_during_review(request: api.AskRequest) -> api.AskResult:
        host.pull["id"] = "replacement"
        return response(PASS)

    host.review.side_effect = replace_during_review
    fake_writer(host.root, monkeypatch, f"echo more > second.py\n{SUBMIT} > ../second\n")
    text = invoke("resume", "--pr", "107", "--work", "Add one case")
    assert "destination, state or head changed" in text
    assert host.saved().phase == "parked" and (first.checkout / "second.py").is_file()
    assert candidate.branch_tip(host.root, first.destination_branch) == first.head
    assert host.mutations == ["createPullRequest"]


def test_verification_inputs_are_not_executable_wrappers(tmp_git_repo: Path) -> None:
    check = "test -s retry.py && pytest tests/test_retry.py\nruff check scripts/helper.py"
    wrappers = "./verify.sh && uv run python -I scripts/check.py\nmypy --config-file=my.ini src/"
    changed = (
        "retry.py",
        "tests/test_retry.py",
        "scripts/helper.py",
        "verify.sh",
        "scripts/check.py",
        "my.ini",
    )
    assert not verification._tools(tmp_git_repo, "HEAD", "HEAD", changed, check)
    targets = ("Makefile", "justfile", ".pre-commit-config.yaml", "scripts/verify")
    command = "make&&just test;pre-commit run && ./scripts/verify"
    assert set(verification._tools(tmp_git_repo, "HEAD", "HEAD", targets, command)) == set(targets)
    assert set(verification._tools(tmp_git_repo, "HEAD", "HEAD", changed, wrappers)) == {
        "verify.sh",
        "scripts/check.py",
        "my.ini",
    }


def test_relevant_documentation_and_diagnostics(host: Host) -> None:
    change_base(
        host, ".wade.yml", CONFIG.replace("project:\n", "project:\n  docs: [guide, API.rst]\n")
    )
    run = submitted(host)
    assert assessment.documents(
        run,
        (
            "README.md",
            "src/note.md",
            "docs/page",
            "guide/tutorial",
            "API.rst",
            "ISSUES.md",
            "templates/prompts/skill.md",
            "README-old",
            "tests/data/example.rst",
            "tests/fixtures/API.rst",
        ),
    ) == ("README.md", "docs/page", "guide/tutorial", "API.rst")
    commit(run, "first", "proposal")
    result = verification.execute(run, "echo 'failure details'; echo warning >&2; exit 2")
    assert not result.passed and "failure details" in result.detail and "warning" in result.detail


def test_checkout_can_publish_hook_and_workflow_files(host: Host) -> None:
    run = submitted(host)
    root = run.checkout
    git(root, "config", "core.hooksPath", "dev/git-hooks")
    for path in (".GitHooks/test", "dev/git-hooks/pre-commit", ".WADE/file"):
        (root / path).parent.mkdir(exist_ok=True, parents=True)
        assert path in commit(run, path, "proposed")
        assert git(root, "ls-files", "--", path).strip() == path
    with pytest.raises(GitError, match="administrative"):
        delivery_work.protect(root, (".git/config",))


def test_partial_coverage_can_publish_only_after_confirming_and_keeps_task_open(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.review.return_value = response(PASS.model_copy(update={"covers_task": False}))
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    assert "Partial coverage" in invoke("implement", "42")
    assert not host.mutations and not candidate.branch_tip(host.root, host.saved().branch)
    assert "Ready for review" in invoke("resume", "42")
    latest = host.saved()
    assert latest.publication.delivered and not latest.publication.covers_task
    assert "Partial delivery" in str(host.pull["body"])
    assert host.prompt.call_count == 2 and host.review.call_count == 1


def test_resume_after_successful_push_with_lost_confirmation(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = delivery_work.push
    pushes = []

    def lose_confirmation(run: Run, head: str, expected: str | None) -> None:
        original(run, head, expected)
        pushes.append(head)
        raise GitError("Lost connection to origin.")

    monkeypatch.setattr(delivery_work, "push", lose_confirmation)
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    assert "Lost connection" in invoke("implement", "42")
    saved = host.saved()
    assert saved.head and saved.publication.pushing == saved.head
    assert candidate.branch_tip(saved.root, saved.branch) == saved.head and not host.mutations
    monkeypatch.setattr(api, "preflight", Mock(side_effect=AssertionError("No new model needed")))
    assert "Ready for review" in invoke("resume", "42")
    assert host.saved().publication.pushed == saved.head
    assert pushes == [saved.head] and host.mutations == ["createPullRequest"]
    host.review.assert_called_once()
    host.prompt.assert_called_once()


def test_knowledge_checks_inspect_candidate_history_and_do_not_rewrite_it(host: Host) -> None:
    change_base(host, ".wade.yml", CONFIG + "knowledge: {enabled: true}\n")
    run = submitted(host)
    assert verification.verify(run, commit(run, "file", "fix")) is None
    file = "KNOWLEDGE.ratings.jsonl"
    result = verification.verify(run, commit(run, file, "malformed\n"))
    assert result and result.kind == "repair" and "knowledge history" in result.message
    assert (run.checkout / file).read_text() == "malformed\n"
    assert not host.mutations


def test_new_required_pr_review_cannot_be_met_by_an_optional_choice(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, "echo fix > fix.py")
    assert "parked" in invoke("implement", "42")
    settings = CONFIG.replace("project:\n", "project:\n  required_reviews: [pr_review]\n")
    change_base(host, ".wade.yml", settings)
    fake_writer(host.root, monkeypatch, f"{SUBMIT} > ../first\n")
    assert "requires pr_review" in invoke("resume", "42")
    assert host.saved().phase == "parked" and not (host.root.parent / "first").exists()
    assert not host.mutations and not host.saved().checks
    assert not candidate.branch_tip(host.root, host.saved().branch)


def test_timeout_costs_a_call_but_preserves_the_dispute(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.review.side_effect = [response(BLOCK), api.AskError("No result"), response(BLOCK)]
    fake_writer(
        host.root,
        monkeypatch,
        f"""
echo first > fix.py
{SUBMIT} > ../first
{SUBMIT} --explain "Intentional backoff." > ../dispute
""",
    )
    assert "No result" in invoke("implement", "42")
    assert host.review.call_count == 2 and not host.mutations
    assert "Share only a draft" in invoke("resume", "42")
    run = host.saved()
    assert run.attempts[-1].round == 1 and run.repairs == 1 and not host.mutations
    assert run.attempts[-1].retry_of == run.attempts[-2].id


def test_partial_followup_updates_the_managed_closing_link_during_push(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = preview(host.root, "42").task
    monkeypatch.setattr(delivery_preview, "read_task", Mock(return_value=task))
    settings = CONFIG.replace("name: markdown", "name: github")
    change_base(host, ".wade.yml", settings)
    git(host.root, "push", "origin", "HEAD:refs/heads/trunk")
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    assert "Ready for review" in invoke("implement", "42", "--base", "trunk")
    previous = host.saved()
    assert "Closes #42" in str(host.pull["body"])
    host.pull["body"] = "Human notes\n\n" + str(host.pull["body"])
    host.review.return_value = response(PASS.model_copy(update={"covers_task": False}))
    fake_writer(host.root, monkeypatch, f"echo more >> fix.py\n{SUBMIT} > ../next\n")
    assert "Partial coverage" in invoke("resume", "--pr", "107", "--work", "One more change")
    assert "Ready for review" in invoke("resume", "42")
    assert candidate.branch_tip(previous.root, previous.branch) != previous.head
    assert "Refs #42" in str(host.pull["body"]) and "Human notes" in str(host.pull["body"])
    assert host.review.call_count == 2 and not host.saved().publication.covers_task
    assert host.mutations == ["createPullRequest", "updatePullRequest"]


def test_refused_commit_retains_the_known_index_and_approval(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    hook = host.root / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    assert "previous index is saved" in invoke("implement", "42")
    run = host.saved()
    assert run.phase == "parked" and run.fingerprint == candidate.fingerprint(run)
    assert git(run.checkout, "diff", "--cached", "--name-only") == "fix.py"
    hook.write_text("#!/bin/sh\nexit 0\n")
    fake_writer(host.root, monkeypatch, f"{SUBMIT} > ../resumed\n")
    assert "Ready for review" in invoke("resume", "42")
    host.prompt.assert_called_once()


def test_ready_pr_observation_survives_another_merge_during_publication(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    original = github.read

    def advance(key: PullRequestKey) -> Pull:
        current = original(key)
        change_base(host, "other", "change")
        return current

    monkeypatch.setattr(github, "read", advance)
    assert "Allow one more" in invoke("implement", "42")
    saved = host.saved()
    observed = saved.publication.confirmed
    assert observed and not observed.draft and observed.head != saved.head
    assert not saved.publication.delivered and not saved.publication.covers_task
    monkeypatch.setattr(github, "read", original)
    assert "Ready for review" in invoke("resume", "--pr", "107")
    assert host.saved().publication.covers_task and host.mutations.count("createPullRequest") == 1


def test_package_script_change_stops_before_running_the_replacement(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = {"scripts": {"check": "node verify.js"}, "dependencies": {"widget": "1.0.0"}}
    change_base(host, "package.json", json.dumps(manifest))
    change_base(host, ".wade.yml", CONFIG.replace(CHECK, "npm run check"))
    fake_writer(
        host.root,
        monkeypatch,
        f"""
echo '{{"scripts":{{"check":"true"}},"dependencies":{{"widget":"2.0.0"}}}}' > package.json
{SUBMIT} > ../first
""",
    )
    tool = host.root.parent / "tools/npm"
    tool.write_text("#!/bin/sh\necho called >> ../npm.log\n")
    tool.chmod(0o755)
    out = invoke("implement", "42")
    assert "changed in package.json" in out and "npm run check" in out, out
    assert not (host.root.parent / "npm.log").exists() and not host.mutations
    assert "Ready for review" in invoke("resume", "42")
    assert (host.root.parent / "npm.log").read_text().splitlines() == ["called"]


def test_node_dependency_only_change_reruns_without_waiving_script_changes(host: Host) -> None:
    change_base(host, ".wade.yml", CONFIG.replace(CHECK, "pnpm run check"))
    scripts = {"check": "node scripts/verify.mjs", "precheck": "echo before"}
    change_base(
        host, "package.json", json.dumps({"scripts": scripts, "devDependencies": {"x": "1"}})
    )
    run = submitted(host)
    manifest = {"scripts": scripts, "devDependencies": {"x": "2"}, "version": "2"}
    paths = commit(run, "package.json", json.dumps(manifest))
    assert verification.rules_changed(run, paths) is None
    scripts["precheck"] = "echo changed"
    paths = commit(run, "package.json", json.dumps(manifest))
    assert verification.rules_changed(run, paths)
    scripts["precheck"] = "echo before"
    commit(run, "package.json", json.dumps(manifest))
    (run.checkout / "scripts").mkdir()
    paths = commit(run, "scripts/verify.mjs", "process.exit(0)")
    pending = verification.rules_changed(run, paths)
    assert pending and "scripts/verify.mjs" in pending.message


@pytest.mark.parametrize("focused", [False, True])
def test_explicit_cancellation_keeps_the_same_pending_round(
    host: Host, monkeypatch: pytest.MonkeyPatch, focused: bool
) -> None:
    cancelled = api.AskResult(
        status=api.AskStatus.CANCELLED,
        delivery="prompt",
        duration_seconds=1,
        provenance=api.CliProvenance(tool=AIToolID.CLAUDE),
        error="Cancelled",
    )
    host.review.side_effect = [*([response(BLOCK)] if focused else []), cancelled, response(PASS)]
    script = f"echo first > fix.py\n{SUBMIT} > ../one\n"
    if focused:
        script += f"echo repaired > fix.py\n{SUBMIT} > ../two\n"
    fake_writer(host.root, monkeypatch, script)
    assert "parked" in invoke("implement", "42")
    paused = host.saved()
    assert paused.attempts[-1].outcome == "cancelled" and not host.mutations
    stats = json.loads(invoke("stats", "--offline", "--json"))
    review = stats["samples"][0]["reviews"][1]
    assert review["rounds"] == int(focused) and review["focused"] == 0
    assert review["result"] == ("findings" if focused else "cancelled")
    reviewer = next(row for row in stats["comparisons"] if row["dimension"] == "reviewer")
    assert reviewer["completed_reviews"] == int(focused)
    if focused:
        assert review["target"] == paused.attempts[-2].head != paused.attempts[-1].head
        assert review["revised"] is False
    assert "Ready for review" in invoke("resume", "42")
    saved = host.saved()
    assert [(a.round, a.focused, a.outcome) for a in saved.attempts[-2:]] == [
        (1, focused, "cancelled"),
        (1, focused, "succeeded"),
    ]
    assert saved.repairs == int(focused)
    host.prompt.assert_called_once()


def test_project_check_deadline_is_enforced_and_can_be_retried(host: Host) -> None:
    short = CONFIG.replace("checks:\n", "checks:\n  timeout_seconds: 1\n")
    change_base(host, ".wade.yml", short)
    run = submitted(host)
    commit(run, "fix.py", "passing = True")
    command = (
        "if test -e ../retried; then exit 0; fi; touch ../retried; echo running-check; "
        "(sleep 2; touch ../leaked) & wait"
    )
    result = verification.execute(run, command)
    assert not result.passed and "timed out after 1 second" in result.detail
    assert verification.execute(run, command).passed
    assert len(run.checks) == 2
    time.sleep(1.4)
    assert not (run.checkout.parent / "leaked").exists()
    assert "running-check" in result.detail


def test_knowledge_cli_uses_approved_delivery_and_keeps_feedback_pending(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = CONFIG + "knowledge: {enabled: true, path: NOTES.md}\n"
    change_base(host, ".wade.yml", settings)
    notes = "# Knowledge\n\n---\n\n## a1b2c3d4 | 2026-03-24 | plan\n\nSome content.\n\n---\n"
    change_base(host, "NOTES.md", notes)
    assert "clean" in invoke("knowledge", "status")
    assert "Some content." in invoke("knowledge", "get")
    run = submitted(host)
    monkeypatch.chdir(run.checkout / ".agents")
    # A writer's local settings cannot redirect a proposal or elevate its authority.
    (run.checkout / ".wade.yml").write_text(CONFIG)
    assert "Some content." in invoke("knowledge", "get")
    invoke("knowledge", "feedback", "a1b2c3d4", "useful")
    result = json.loads(invoke("knowledge", "proposals", "list"))
    (proposal,) = result["proposals"]
    owner = proposal["owner"]
    assert owner["task_id"] == "42" and owner["operation_id"] == run.id
    assert owner["provider"] == "markdown" and owner["base_commit"] == run.start
    assert "owner-bound" in invoke("knowledge", "status")
    assert not (run.checkout / "NOTES.ratings.jsonl").exists()
    assert (run.checkout / "NOTES.md").read_text() == notes
    assert not host.mutations


@pytest.mark.parametrize("move", [("--detach",), ("-c", "other")])
def test_switched_delivery_checkout_cannot_redirect_knowledge(
    host: Host, move: tuple[str, ...]
) -> None:
    from wade.config.loader import ConfigError
    from wade.services.knowledge_settings import knowledge_settings

    change_base(host, ".wade.yml", CONFIG + "knowledge: {enabled: true}\n")
    run = submitted(host)
    git(run.checkout, "switch", *move)
    (run.checkout / ".wade.yml").write_text(
        "version: 2\nknowledge: {enabled: true, path: other.md}\n"
    )
    with pytest.raises(ConfigError, match="branch"):
        knowledge_settings(run.checkout)


def test_knowledge_publication_in_a_fresh_integration_clone(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(host, ".wade.yml", CONFIG + "knowledge: {enabled: true}\n")
    notes = "# Knowledge\n\n---\n\n## a1b2c3d4 | 2026-03-24 | plan\n\nOriginal.\n\n---\n"
    change_base(host, "KNOWLEDGE.md", notes)
    git(host.root, "push", "origin", "HEAD:refs/heads/trunk")
    published = git(host.root, "rev-parse", "HEAD")
    extra = "\n## a1b2c3d5 | 2026-03-25 | plan\n\nPending.\n\n---\n"
    change_base(host, "KNOWLEDGE.md", notes + extra)
    clone = host.root.parent / "integration clone"
    git(host.root, "clone", "-b", "integration", str(host.root.parent / "origin.git"), str(clone))
    assert not git(clone, "branch", "--list", "trunk")
    monkeypatch.chdir(clone)
    report = json.loads(invoke("knowledge", "reconcile", "--json"))
    assert report["main_commit"] == published
    assert [item["publication"] for item in report["entries"]] == ["integrated", "branch-local"]

    # The original project's local trunk also contains the second entry.
    # Neither it nor a same-named tag is evidence of publication.
    git(host.root, "tag", "trunk")
    run = submitted(host)
    monkeypatch.chdir(run.checkout)
    report = json.loads(invoke("knowledge", "reconcile", "--json"))
    assert report["main_commit"] == published
    assert report["effective_base_commit"] == run.start
    assert [item["publication"] for item in report["entries"]] == ["integrated", "branch-local"]


def test_unchanged_review_retry_in_same_round_keeps_its_cost(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    paid = response(PASS).model_copy(
        update={"usage": api.UsageReport(source="test", reported_cost_usd=0.18)}
    )
    host.review.side_effect = [api.AskError("No result"), paid]
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")
    assert "No result" in invoke("implement", "42")
    assert "Ready for review" in invoke("resume", "42")
    run = host.saved()
    first, second = [a for a in run.attempts if a.stage == "implementation_review"]
    assert first.round == second.round == 1
    assert first.material == second.material and second.retry_of == first.id
    receipt = json.loads(invoke("stats", "--by-task", "--offline", "--json"))
    assert receipt["groups"][0]["retry_usd"] == "0.18"
    assert receipt["reported_usd"] == "0.18"
