"""Optional test-first and documentation writers in one real delivery checkout."""

from __future__ import annotations

import json
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.models.ai import AIToolID

from tests.integration import test_delivery, test_planning
from tests.integration.delivery_project import PASS, PR, RULES, fake_writer, git
from tests.integration.test_delivery import SUBMIT, Host, invoke, response

host = test_delivery.host
CHECK = "sh check.sh"
SETTINGS = f"""checks:
  code: [{CHECK}]
recipes:
  definitions:
    focused:
      planning: direct
      test_writer: codex
      docs_writer: codex
      implementation_review: {{runner: wade, tool: claude, max_rounds: 1}}
"""
SCRIPT = """set -eu
echo check >> ../check-runs
if test -f ../broken; then echo 'runner unavailable' >&2; exit 2; fi
if test -f tests/retry.sh; then sh tests/retry.sh; fi
"""
TEST = """test "$(cat limit)" = 1 || { echo "Expected one retry"; exit 1; }
"""
MISSING = PASS.model_copy(update={"docs": "missing", "docs_reason": "Document the retry limit."})
DOCUMENTED = PASS.model_copy(update={"docs": "updated", "docs_paths": ("README.md",)})


def proposal(path: str, before: str, after: str, **extra: object) -> api.AskResult:
    return api.AskResult(
        status=api.AskStatus.SUCCEEDED,
        duration_seconds=1,
        delivery="prompt",
        provenance=api.CliProvenance(tool=AIToolID.CODEX),
        output=api.JsonOutput(
            value={"edits": [{"path": path, "before": before, "after": after}], **extra}
        ),
    )


def regression(test: str = TEST, path: str = "tests/retry.sh") -> api.AskResult:
    return proposal(path, "", test, check=1, expected_failure="Expected one retry")


def setup(host: Host, monkeypatch: pytest.MonkeyPatch, settings: str = SETTINGS) -> None:
    root = host.root
    (root / ".wade.yml").write_text(RULES + settings)
    (root / "limit").write_text("2\n")
    (root / "README.md").write_text("# Retry\n\nNo documented limit.\n")
    (root / "check.sh").write_text(SCRIPT)
    git(root, "add", ".wade.yml", "limit", "check.sh", "README.md")
    git(root, "commit", "-m", "Configure specialists")
    git(root, "push", "origin", "HEAD:refs/heads/integration")
    monkeypatch.setattr(
        api,
        "preflight",
        lambda req: Mock(unmet=(), provenance=api.CliProvenance(tool=req.backend.tool)),
    )


def test_two_writers_see_different_material_and_return_to_one_run(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    requests = []
    replies = iter(
        [
            regression(),
            response(MISSING),
            proposal("README.md", "No documented limit.", "Retry once."),
            response(DOCUMENTED),
        ]
    )

    def ask(req: api.AskRequest) -> api.AskResult:
        requests.append(req)
        return next(replies)

    host.review.side_effect = ask
    fake_writer(
        host.root,
        monkeypatch,
        f"""
printf '%s' "$*" > ../instructions
test -f tests/retry.sh
test "$(cat limit)" = 2
echo 1 > limit
{SUBMIT} > ../first
{SUBMIT} > ../again
""",
    )
    preview = invoke("implement", "42", "--recipe", "focused", "--preview")
    assert "Test first" in preview and "Documentation writer" in preview and "codex" in preview
    assert not host.review.called
    result = invoke("implement", "42", "--recipe", "focused")
    assert "Ready for review" in result, result
    run = host.saved()
    assert run.pr == PR and run.repairs == 0
    assert [(a.stage, a.focused) for a in run.attempts] == [
        ("test_writer", False),
        ("writer", False),
        ("implementation_review", False),
        ("docs_writer", False),
        ("implementation_review", True),
    ]
    assert all(a.finished and a.outcome == "succeeded" for a in run.attempts)
    assert run.attempts[2].assessment == MISSING
    assert (run.checkout / "README.md").read_text() == "# Retry\n\nRetry once.\n"
    assert (run.checkout / "tests/retry.sh").read_text() == TEST
    assert (host.root / "limit").read_text() == "2\n"
    assert not (host.root / "tests/retry.sh").exists()
    assert git(run.checkout, "status", "--porcelain") == ""
    assert (host.root.parent / "first").read_bytes() == (host.root.parent / "again").read_bytes()
    assert (host.root.parent / "check-runs").read_text().splitlines() == ["check"] * 4
    assert "Expected one retry" in (host.root.parent / "instructions").read_text()
    assert "Keep one retry per call" in requests[0].prompt
    assert "Document the retry limit." in requests[2].prompt
    assert [r.backend.tool for r in requests] == ["codex", "claude", "codex", "claude"]
    assert all(
        r.response_schema and api.RestrictionChannel.FILE_EDITS in r.require_blocked
        for r in requests
    )
    state = json.loads(invoke("resume", "--pr", "107", "--json"))
    assert state["test_first"]["observed"] and state["test_first"]["command"] == CHECK


def test_setup_problem_is_not_a_red_test_or_a_spent_repair(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    broken = host.root.parent / "broken"
    broken.touch()
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT}")
    out = invoke("implement", "42", "--recipe", "focused")
    assert "setup" in out.lower() and "runner unavailable" in out
    assert not host.review.called and host.saved().repairs == 0 and not host.mutations
    broken.unlink()
    host.review.side_effect = [regression(), response(PASS)]
    assert "Ready for review" in invoke("resume", "42")
    assert host.saved().pr == PR


@pytest.mark.parametrize(
    "test", ["exit 0\n", "echo unrelated; exit 1\n", "echo unrelated; exit 2\n"]
)
def test_wrong_failure_or_unexpected_pass_cannot_start_implementation(
    host: Host, monkeypatch: pytest.MonkeyPatch, test: str
) -> None:
    setup(host, monkeypatch)
    host.review.return_value = regression(test)
    fake_writer(host.root, monkeypatch, "touch ../launched")
    out = invoke("implement", "42", "--recipe", "focused")
    assert "parked" in out and not (host.root.parent / "launched").exists()
    saved = host.saved()
    assert not saved.repairs and not host.mutations
    assert [a.stage for a in saved.attempts] == ["test_writer"] and not saved.pr
    assert "parked" in invoke("resume", "42")
    assert host.review.call_count == 1


@pytest.mark.parametrize(
    "existing,substitute",
    [
        (False, ""),
        (False, "echo 'exit 0' > tests/retry.sh"),
        (True, "sed 's/^/#/' ../saved-test > tests/retry.sh"),
    ],
)
def test_weakening_the_regression_test_does_not_make_it_pass(
    host: Host, monkeypatch: pytest.MonkeyPatch, substitute: str, existing: bool
) -> None:
    setup(host, monkeypatch)
    change = regression()
    if existing:
        (host.root / "tests").mkdir(exist_ok=True)
        original = "# Regression cases\n"
        test_delivery.change_base(host, "tests/retry.sh", original)
        change = proposal(
            "tests/retry.sh",
            original,
            original + TEST,
            check=1,
            expected_failure="Expected one retry",
        )
    host.review.side_effect = [change, response(PASS)]
    fake_writer(
        host.root,
        monkeypatch,
        f"""
echo 1 > limit
mv tests/retry.sh ../saved-test
{substitute}
{SUBMIT} > ../rejected
""",
    )
    invoke("implement", "42", "--recipe", "focused")
    assert (
        not host.mutations
        and "regression test" in (host.root.parent / "rejected").read_text().lower()
    )
    fake_writer(host.root, monkeypatch, f"mv ../saved-test tests/retry.sh\n{SUBMIT}")
    assert "Ready for review" in invoke("resume", "42")
    assert sum(a.stage == "test_writer" for a in host.saved().attempts) == 1


@pytest.mark.parametrize(
    "path", ["limit", "../test_escape.py", "tests/../../test_escape.py", "tests/conftest.py"]
)
def test_reject_out_of_job_files_before_applying_any_edits(
    host: Host, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    setup(host, monkeypatch)
    result = regression()
    assert isinstance(result.output, api.JsonOutput)
    data = result.output.value
    assert isinstance(data, dict)
    data["edits"].append({"path": path, "before": "2" if path == "limit" else "", "after": "1"})
    host.review.return_value = result
    fake_writer(host.root, monkeypatch, "touch ../launched")
    assert "parked" in invoke("implement", "42", "--recipe", "focused")
    run = host.saved()
    assert not (host.root.parent / "launched").exists()
    assert not (host.root.parent / "test_escape.py").exists()
    assert not (run.checkout / "tests" / "retry.sh").exists()
    assert git(run.checkout, "status", "--porcelain") == ""


def test_invalid_doc_change_remains_advice_without_writing_code(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch, SETTINGS.replace("      test_writer: codex\n", ""))
    host.review.side_effect = [response(MISSING), proposal("limit", "1", "0")]
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT} > ../done\n")
    assert "Ready for review" in invoke("implement", "42", "--recipe", "focused")
    run = host.saved()
    assert run.repairs == 0 and (run.checkout / "limit").read_text() == "1\n"
    assert "non-documentation" in (run.attempts[-1].warning or "")
    assert host.review.call_count == 2


@pytest.mark.parametrize("code", [2, 101])
def test_test_first_accepts_the_expected_assertion_with_runner_exit_codes(
    host: Host, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    setup(host, monkeypatch)
    draft = regression(TEST.replace("exit 1", f"exit {code}"))
    assert isinstance(draft.output, api.JsonOutput)
    assert isinstance(draft.output.value, dict)
    draft.output.value["edits"].append(
        {"path": "fixtures/input.txt", "before": "", "after": "2", "supporting": True}
    )
    host.review.side_effect = [draft, response(PASS)]
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT}\n")
    assert "Ready for review" in invoke("implement", "42", "--recipe", "focused")
    run = host.saved()
    assert run.test_first and run.test_first.observed
    assert "fixtures/input.txt" in run.test_first.paths


def test_fresh_work_on_a_pr_demonstrates_the_failure_on_that_pr(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    fake_writer(
        host.root,
        monkeypatch,
        f"echo '# prior change' >> check.sh\necho add > change.txt\n{SUBMIT}",
    )
    assert "settings" in invoke("implement", "42")
    assert "Ready for review" in invoke("resume", "42")
    before = host.saved()
    from wade.services.delivery import flow

    host.review.side_effect = [regression(), response(PASS)]
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT}")
    host.prompt.reset_mock()
    reply = flow.continue_pr(
        before, "Change limit", "continue", show=lambda _: None, recipe="focused"
    )
    assert reply.kind == "published", reply.message
    run = host.saved()
    assert any(
        "check.sh" in call.args[0] and "settings" in call.args[0]
        for call in host.prompt.call_args_list
    )
    assert run.start == before.head and run.pr == before.pr and run.checkout == before.checkout
    assert run.test_first and run.test_first.observed


def test_correct_setup_reuses_the_proposed_test_without_paying_for_another_author(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    broken = host.root.parent / "broken"

    def simulate(req: api.AskRequest) -> api.AskResult:
        if req.backend.tool == "codex":
            broken.touch()
            return regression()
        return response(PASS)

    host.review.side_effect = simulate
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT}")
    assert "runner unavailable" in invoke("implement", "42", "--recipe", "focused")
    saved = host.saved()
    assert (
        not saved.checks
        and not saved.repairs
        and saved.test_first
        and not saved.test_first.observed
    )
    broken.unlink()
    assert "Ready for review" in invoke("resume", "42")
    assert host.review.call_count == 2
    assert host.saved().test_first and len(host.saved().checks) == 1


def test_a_developer_can_remove_an_unproved_proposal_and_request_a_new_test(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    host.review.side_effect = [regression("exit 0\n"), regression(), response(PASS)]
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT}")
    result = invoke("implement", "42", "--recipe", "focused")
    assert "already passes" in result and "resume" in result
    old = host.saved()
    assert old.test_first and not old.test_first.observed
    git(old.checkout, "rm", "-fq", "tests/retry.sh")
    host.prompt.side_effect = lambda question, *_: "another test" not in question
    assert "parked" in invoke("resume", "42")
    assert host.review.call_count == 1
    host.prompt.side_effect = None
    assert "Ready for review" in invoke("resume", "42")
    assert [a.stage for a in host.saved().attempts] == [
        "test_writer",
        "test_writer",
        "writer",
        "implementation_review",
    ]


def test_docs_writer_refreshes_a_unique_edit_after_an_unrelated_line_changes(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch, SETTINGS.replace("      test_writer: codex\n", ""))

    def change(req: api.AskRequest) -> api.AskResult:
        path = host.saved().checkout / "README.md"
        if req.backend.tool == "claude":
            return response(DOCUMENTED if "Retry once." in path.read_text() else MISSING)
        path.write_text("Additional note\n" + path.read_text())
        return proposal("README.md", "No documented limit.", "Retry once.")

    host.review.side_effect = change
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT}")
    assert "Ready for review" in invoke("implement", "42", "--recipe", "focused")
    readme = (host.saved().checkout / "README.md").read_text()
    assert "Additional note" in readme and "Retry once." in readme


def test_documentation_proposal_cannot_overwrite_a_late_edit(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch, SETTINGS.replace("      test_writer: codex\n", ""))

    def change(req: api.AskRequest) -> api.AskResult:
        if req.backend.tool == "claude":
            return response(MISSING)
        (host.saved().checkout / "README.md").write_text("Another editor\n")
        return proposal("README.md", "No documented limit.", "Retry once.")

    host.review.side_effect = change
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT}")
    assert "parked" in invoke("implement", "42", "--recipe", "focused")
    assert not host.mutations
    saved = host.saved()
    assert (saved.checkout / "README.md").read_text() == "Another editor\n"
    assert saved.repairs == 0 and not saved.pr


def test_inline_plan_refresh_runs_test_on_the_updated_starting_code(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch, SETTINGS.replace("planning: direct", "planning: if_missing"))
    test = regression("test -s fix.py || { echo 'Expected one retry'; exit 1; }\n")
    host.review.side_effect = [
        response(test_planning.BLOCK),
        response(test_planning.CLEAN),
        test,
        response(PASS),
    ]
    source = test_planning.file(host)
    test_planning.planner(host, monkeypatch, f'{SUBMIT} --plan "{source}"')
    assert "Specify rollback" in invoke("implement", "42", "--recipe", "focused")
    test_delivery.change_base(host, "new.txt", "During planning")
    test_planning.file(host, test_planning.PLAN + "\n## Rollback\nRevert the cap.\n")
    out = invoke("resume", "42")
    assert "Ready for review" in out, out
    saved = host.saved()
    author = next(a for a in saved.attempts if a.stage == "test_writer")
    assert saved.trusted and author.head == saved.trusted.revision
    assert "Revert the cap" in host.review.call_args_list[2].args[0].prompt


def test_replaced_check_requires_approval_then_verifies_preserved_test(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    host.review.side_effect = [regression(), response(PASS)]
    fake_writer(host.root, monkeypatch, "echo 1 > limit")
    assert "parked" in invoke("implement", "42", "--recipe", "focused")
    updated = "sh check.sh && echo verified > ../replacement"
    test_delivery.change_base(host, ".wade.yml", RULES + SETTINGS.replace(CHECK, updated))
    fake_writer(host.root, monkeypatch, SUBMIT)
    host.prompt.return_value = False
    assert "Writer not started" in invoke("resume", "42")
    assert not (host.root.parent / "replacement").exists()
    host.prompt.return_value = True
    result = invoke("resume", "42")
    assert "Ready for review" in result, result
    assert (host.root.parent / "replacement").read_text().strip() == "verified"
    assert any("regression" in item.args[0].lower() for item in host.prompt.call_args_list)


def test_sibling_test_can_be_updated_without_weakening_regression(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    (host.root / "tests").mkdir(exist_ok=True)
    test_delivery.change_base(
        host, "tests/retry.sh", 'test "$(cat limit)" = 2\n\n# Regression cases\n'
    )
    host.review.side_effect = [
        proposal(
            "tests/retry.sh",
            "# Regression cases\n",
            "# Regression cases\n" + TEST,
            check=1,
            expected_failure="Expected one retry",
        ),
        response(PASS),
    ]
    fake_writer(
        host.root,
        monkeypatch,
        f"""echo 1 > limit
sed '1s/= 2/= 1/' tests/retry.sh > ../edited
mv ../edited tests/retry.sh
echo 'test -s limit' >> tests/retry.sh
{SUBMIT}""",
    )
    result = invoke("implement", "42", "--recipe", "focused")
    assert "Ready for review" in result, result
    assert (host.saved().checkout / "tests/retry.sh").read_text().endswith(TEST + "test -s limit\n")


def test_green_base_after_fix_allows_recovery_before_test_proposal(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    test_delivery.change_base(host, "check.sh", "exit 1\n")
    host.review.side_effect = [regression(), response(PASS)]
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT}")
    assert "setup" in invoke("implement", "42", "--recipe", "focused").lower()
    assert not host.review.called
    test_delivery.change_base(host, "check.sh", SCRIPT)
    result = invoke("resume", "42")
    assert "Ready for review" in result, result
    assert host.saved().start == git(host.root, "rev-parse", "HEAD")


def test_edited_unproved_test_can_be_proved_but_not_unrelated_work(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    host.review.side_effect = [regression("exit 0\n"), response(PASS)]
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT}")
    assert "already passes" in invoke("implement", "42", "--recipe", "focused")
    checkout = host.saved().checkout
    (checkout / "tests/retry.sh").write_text(TEST)
    (checkout / "local").write_text("Keep local edits")
    assert "parked" in invoke("resume", "42")
    assert host.review.call_count == 1 and (checkout / "local").read_text() == "Keep local edits"
    (checkout / "local").rename(host.root.parent / "local")
    host.prompt.return_value = False
    assert "parked" in invoke("resume", "42")
    host.prompt.return_value = True
    result = invoke("resume", "42")
    assert "Ready for review" in result, result
    assert host.review.call_count == 2


def test_source_line_in_traceback_does_not_establish_an_assertion_failure(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    test_delivery.change_base(
        host,
        "check.sh",
        """if test -f tests/retry.sh; then
echo '>       assert limit() == 1, "Expected one retry"'
echo 'E       NameError: name limit is not defined'
exit 1
fi
""",
    )
    host.review.return_value = regression('assert limit() == 1, "Expected one retry"\n')
    fake_writer(host.root, monkeypatch, "touch ../launched")
    result = invoke("implement", "42", "--recipe", "focused")
    assert "test setup" in result and not (host.root.parent / "launched").exists()


def test_sibling_test_can_be_added_to_a_new_regression_file(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    host.review.side_effect = [regression(), response(PASS)]
    fake_writer(
        host.root,
        monkeypatch,
        f"""echo 1 > limit
echo 'test -s limit' >> tests/retry.sh
{SUBMIT}""",
    )
    out = invoke("implement", "42", "--recipe", "focused")
    assert "Ready for review" in out, out
    run = host.saved()
    assert run.repairs == 0
    assert (run.checkout / "tests/retry.sh").read_text() == TEST + "test -s limit\n"
