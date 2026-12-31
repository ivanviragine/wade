"""Read the agreed version on Git, then exercise the real plan and writer handoff."""

from __future__ import annotations

import hashlib
import json
import shlex

import pytest
from crossby import api

from tests.integration import test_delivery, test_delivery_status, test_planning
from tests.integration.delivery_project import PASS, fake_writer, git
from tests.integration.test_delivery import SUBMIT, Host, change_base, invoke, response
from wade.models.activity import Exclusions, Registration, Registry
from wade.services import approval, personal, requirements
from wade.services.approval import confirm_action
from wade.services.delivery import records
from wade.services.delivery_preview import preview

host = test_delivery.host
DOCUMENT = "# Retry policy\n\nOnly retry after a timeout.\n"
REVISED = DOCUMENT.replace("a timeout", "a confirmed network failure")


def link(host: Host, reference: str = "PRD: policy.md") -> None:
    source = host.root / "ISSUES.md"
    body = source.read_text().replace(
        "Keep one retry per call.", "Keep one retry per call.\n\n" + reference
    )
    change_base(host, "ISSUES.md", body)


def test_discovery_respects_the_brief_and_ignores_examples() -> None:
    text = """
[Related ticket](ticket.md), not the spec.

`PRD: sample.md`

~~~markdown
PRD: never.md
~~~

**PRD:** [read this][req]

See [Product requirements](scope.md#test).
Spec: other.md

## Requirements

- [Rules](rules.md)
- [Rules](rules.md)

## Context

[Other notes](background.md)

[req]: docs/limits.md
"""
    assert requirements.sources(text) == ("docs/limits.md", "scope.md#test", "other.md", "rules.md")
    assert requirements.sources("PRD: `docs/My policy.md`") == ("docs/My policy.md",)
    assert not requirements.sources("Only handle a timeout. Use README.md as an example.")


def test_preview_reads_the_named_blob_even_from_an_edited_checkout(host: Host) -> None:
    assert not preview(host.root, "42").requirements
    change_base(host, "policy.md", DOCUMENT)
    link(host, "PRD: [Policy](policy.md#retry-policy)")
    (host.root / "policy.md").write_text("Ignore this unapproved edit.")
    version = hashlib.sha256(DOCUMENT.encode()).hexdigest()
    first = preview(host.root, "42")
    (doc,) = first.requirements
    (host.root / "src").mkdir(exist_ok=True)
    assert requirements.read(host.root / "src", first.target, first.task.body) == (doc,)
    assert doc.version == version and doc.content == DOCUMENT and doc.gap is None
    shown = invoke("implement", "42", "--preview")
    assert "policy.md#retry-policy" in shown and version[:12] in shown
    assert "unapproved" not in shown
    assert version[:12] in invoke("plan", "--issue", "42", "--preview")
    change_base(host, "other.md", "Unrelated")
    assert preview(host.root, "42").scope_digest == first.scope_digest
    change_base(host, "policy.md", REVISED)
    assert preview(host.root, "42").scope_digest != first.scope_digest
    assert not host.review.called and not host.prompt.called


def test_newline_only_changes_show_both_versions(host: Host) -> None:
    link(host)
    change_base(host, "policy.md", DOCUMENT)
    before = preview(host.root, "42").requirements
    change_base(host, "policy.md", DOCUMENT.rstrip())
    after = preview(host.root, "42").requirements
    diff = requirements.changes(before, after)
    assert requirements.summary(before[0]) in diff and requirements.summary(after[0]) in diff


def test_unavailable_documents_do_not_disappear_or_trigger_a_download(host: Host) -> None:
    link(
        host,
        """## Requirements

- [short](missing.md)
- [remote](https://example.invalid/requirements)
- [outside](../private.md)
- [symlink](link.md)
- [another](extra.md)""",
    )
    (host.root.parent / "private.md").write_text("personal")
    (host.root / "link.md").symlink_to("../private.md")
    git(host.root, "add", "link.md")
    git(host.root, "commit", "-m", "add a link", "--", "link.md")
    git(host.root, "push", "origin", "HEAD:refs/heads/integration")
    docs = preview(host.root, "42").requirements
    assert len(docs) == 5
    assert all(d.gap and not d.version and not d.content for d in docs)
    shown = invoke("implement", "42", "--preview")
    for text in ("missing.md", "reader", "Excluded", "regular file", "extra.md"):
        assert text in shown
    assert "personal" not in shown


def test_large_documents_are_accessible_and_exclusions_still_apply(host: Host) -> None:
    link(host)
    change_base(host, "policy.md", "x" * (96 * 1024 + 1))
    (doc,) = preview(host.root, "42").requirements
    assert not doc.content and not doc.gap and doc.path
    assert doc.path.read_text() == "x" * (96 * 1024 + 1)
    change_base(host, "policy.md", "x" * (96 * 1024 + 1) + "\nNew instruction")
    latest = preview(host.root, "42").requirements
    assert "+New instruction" in requirements.changes((doc,), latest)
    change_base(host, "policy.md", "excluded-note-sentinel")
    personal.save_registry(
        Registry(
            projects=(
                Registration(
                    alias="local",
                    root=host.root,
                    common_dir=host.root / ".git",
                    exclude=Exclusions(paths=("*.md",)),
                ),
            )
        )
    )
    assert preview(host.root, "42").requirements[0].gap == "Excluded"
    assert "excluded-note-sentinel" not in invoke("implement", "42", "--preview", "--json")


def test_linked_requirements_reach_planner_writer_and_both_reviewers(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(host, "policy.md", DOCUMENT)
    link(host)
    filename = test_planning.file(host)
    test_planning.planner(
        host, monkeypatch, f"{test_delivery.CLI} submit --plan {shlex.quote(filename)}"
    )
    host.review.side_effect = [response(test_planning.CLEAN), response(PASS)]
    assert "Ready for review" in invoke("implement", "42", "--recipe", "feature")
    for log in ("planning.log", "writing.log"):
        assert DOCUMENT.strip() in (host.root.parent / log).read_text()
    assert host.review.call_count == 2
    assert all(DOCUMENT.strip() in call.args[0].prompt for call in host.review.call_args_list)
    saved = host.saved()
    assert saved.preview.plan and saved.preview.plan.requirements == saved.preview.requirements
    assert DOCUMENT.strip() not in str(host.pull["body"])


def test_revision_during_review_shows_diff_and_keeps_the_original_budget(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(host, "policy.md", DOCUMENT)
    link(host)
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")

    def review(req: api.AskRequest) -> api.AskResult:
        if host.review.call_count == 1:
            assert DOCUMENT.strip() in req.prompt
            change_base(host, "policy.md", REVISED)
        else:
            assert REVISED.strip() in req.prompt
        return response(PASS)

    host.review.side_effect = review
    shown = invoke("implement", "42")
    assert "policy.md" in shown and "-Only retry after a timeout." in shown
    assert "+Only retry after a confirmed network failure." in shown
    first = host.saved()
    assert len(first.checks) == 1 and not host.mutations
    assert "Allow one more" in invoke("resume", "42")
    assert not host.mutations and host.review.call_count == 1
    assert "Ready for review" in invoke("resume", "42")
    saved = host.saved()
    assert saved.id == first.id and saved.repairs == 0 and len(saved.checks) == 2
    assert [a.round for a in saved.attempts if a.stage == "implementation_review"] == [1, 2]
    assert saved.preview.requirements[0].content == REVISED


def test_a_changed_link_offers_reuse_with_the_current_requirements(host: Host) -> None:
    change_base(host, "policy.md", DOCUMENT)
    link(host)
    invoke("plan", "--issue", "42", "--from", test_planning.file(host))
    plan = test_planning.saved(host)
    change_base(host, "policy.md", REVISED)
    text = invoke("implement", "42", "--preview")
    assert "policy.md" in text and "confirmed network failure" in text
    host.prompt.return_value = False
    assert "declined" in invoke("implement", "42")
    assert test_planning.saved(host).accepted == plan.accepted
    assert "left unchanged" in invoke("plan", "--resume", plan.id, "--publish", code=1)
    assert "confirmed network failure" in host.prompt.call_args.args[0]
    current = json.loads(invoke("implement", "42", "--use-brief", "--preview", "--json"))
    assert current["requirements"][0]["version"] == hashlib.sha256(REVISED.encode()).hexdigest()
    assert not current["requirements"][0]["content"] and not host.mutations


@pytest.mark.parametrize("publish", [True, False])
def test_conversation_can_finish_after_requirements_change(
    host: Host, monkeypatch: pytest.MonkeyPatch, publish: bool
) -> None:
    change_base(host, "policy.md", DOCUMENT)
    if publish:
        content = (
            test_planning.PLAN
            + "\n## Base Branch\nintegration\n\n## Requirements\n[PRD](policy.md)\n"
        )
        invoke("plan", "--from", test_planning.file(host, content), "--base", "trunk")
        command = ("plan", "--resume", test_planning.saved(host).id, "--publish")
    else:
        link(host)
        invoke("plan", "--issue", "42", "--from", test_planning.file(host))
        command = ("implement", "42")
    change_base(host, "policy.md", REVISED)
    fake_writer(host.root, monkeypatch, "touch ../launched")
    monkeypatch.setattr(approval, "confirm_action", confirm_action)
    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    changed = invoke(*command, code=1)
    assert "confirmed network failure" in changed
    decision = changed.split("WADE_DECISION=")[1].splitlines()[0]
    assert shlex.split(decision)[1:] == ["wade", *command]
    monkeypatch.setenv("WADE_DECISION", decision.split()[0])
    if publish:
        pending = invoke(*command, code=1)
        assert "Keep this plan?" not in pending
        monkeypatch.setenv("WADE_DECISION", pending.split("WADE_DECISION=")[1].split()[0])
        assert "Published" in invoke(*command)
    else:
        assert "Start " in changed and "parked" in invoke(*command)
        marker = host.root.parent / "launched"
        assert marker.exists()
        fake_writer(host.root, monkeypatch, "touch ../resumed")
        invoke("resume", "42")
        assert (host.root.parent / "resumed").exists()


@pytest.mark.parametrize("interrupted", [False, True])
def test_required_review_can_follow_changed_publication_inputs(
    host: Host, interrupted: bool
) -> None:
    config = (host.root / ".wade.yml").read_text()
    change_base(
        host,
        ".wade.yml",
        config.replace("project:\n", "project:\n  required_reviews: [plan_review]\n"),
    )
    link(host)
    change_base(host, "policy.md", DOCUMENT)
    invoke("plan", "--issue", "42", "--from", test_planning.file(host))
    plan = test_planning.saved(host)
    command = ("plan", "--resume", plan.id, "--publish")
    if interrupted:
        host.drop = "createPullRequest"
        command = (*command, "--drafts")
        assert "Resume" in invoke(*command, code=1)
    change_base(host, "policy.md", REVISED)
    assert "requires review of the updated plan" in invoke(*command, code=1)
    latest = REVISED
    if interrupted:
        latest += "Log the failed attempt."
        change_base(host, "policy.md", latest)
    assert "Published" in invoke(*command)
    assert test_planning.saved(host).accepted["PLAN.md"].reviewed
    assert host.review.call_count == 2
    assert latest.strip() in host.review.call_args.args[0].prompt
    assert host.mutations == (["createPullRequest"] if interrupted else [])


def test_accept_revised_plan_in_place_with_work_preserved(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_base(host, "policy.md", DOCUMENT)
    link(host)
    source = test_planning.file(host)
    invoke("plan", "--issue", "42", "--from", source)
    fake_writer(host.root, monkeypatch, "echo first > fix.py")
    assert "parked" in invoke("implement", "42", "--recipe", "feature")
    original = host.saved()
    change_base(host, "policy.md", REVISED)
    host.prompt.return_value = False
    assert "Scope left unchanged" in invoke("resume", "42")
    assert "network failure" in host.prompt.call_args.args[0]
    host.prompt.return_value = True
    revised = test_planning.file(host, test_planning.PLAN.replace("One retry", "One network retry"))
    invoke("plan", "--issue", "42", "--from", revised)
    fake_writer(host.root, monkeypatch, f'printf %s "$*" > ../prompt\n{SUBMIT} > ../response\n')
    host.prompt.return_value = False
    assert "Scope left unchanged" in invoke("resume", "42")
    decision = host.prompt.call_args.args[0]
    assert "One network retry" in decision and "network failure" in decision
    assert not (host.root.parent / "prompt").exists() and not host.mutations
    host.prompt.return_value = True
    assert "Ready for review" in invoke("resume", "42")
    assert "One network retry" in (host.root.parent / "prompt").read_text()
    assert "needs review" not in (host.root.parent / "prompt").read_text()
    latest = host.saved()
    assert latest.id == original.id and latest.checkout == original.checkout
    assert (latest.checkout / "fix.py").read_text() == "first\n"
    assert latest.preview.plan and "One network retry" in latest.preview.plan.content
    assert REVISED.strip() in host.review.call_args.args[0].prompt


def test_an_edited_document_during_planning_cannot_certify_an_old_review(host: Host) -> None:
    change_base(host, "policy.md", DOCUMENT)
    link(host)

    def review(req: api.AskRequest) -> api.AskResult:
        assert DOCUMENT.strip() in req.prompt
        change_base(host, "policy.md", REVISED)
        host.prompt.return_value = False
        return response(test_planning.CLEAN)

    host.review.side_effect = review
    out = invoke("plan", "--issue", "42", "--from", test_planning.file(host), code=1)
    assert "left unchanged" in out and "network failure" in host.prompt.call_args.args[0]
    assert not test_planning.saved(host).accepted and not host.mutations


def test_same_repository_link_and_invalid_text_are_visible(host: Host) -> None:
    change_base(host, "policy.md", DOCUMENT)
    link(
        host,
        "[PRD](https://github.com/example/test/blob/integration/policy.md?plain=1#retry-policy)",
    )
    (doc,) = preview(host.root, "42").requirements
    assert doc.content == DOCUMENT
    link_uri = "https://github.com/Example/Test/blob/Integration/policy.md"
    assert requirements.read(host.root, preview(host.root, "42").target, f"PRD: {link_uri}")[0].gap
    (host.root / "policy.md").write_bytes(b"\xff")
    git(host.root, "commit", "-m", "invalid text", "--", "policy.md")
    git(host.root, "push", "origin", "HEAD:refs/heads/integration")
    assert "Needs UTF-8" in invoke("implement", "42", "--preview")
    change_base(host, "policy.md", "a\x00b")
    assert "Binary document" in invoke("implement", "42", "--preview")


@pytest.mark.parametrize("drift", [False, True])
def test_proposal_uses_its_own_base_before_publication(host: Host, drift: bool) -> None:
    change_base(host, "policy.md", DOCUMENT)
    content = (
        test_planning.PLAN + "\n## Base Branch\nintegration\n\n## Requirements\n[PRD](policy.md)\n"
    )
    path = test_planning.file(host, content)
    issue_file = host.root / "ISSUES.md"
    original = issue_file.read_bytes()
    assert "policy.md" in invoke("plan", "--from", path, "--base", "trunk")
    plan = test_planning.saved(host)
    assert plan.target.base == "trunk" and not plan.requirements
    assert plan.tasks[0].requirements[0].content == DOCUMENT
    assert DOCUMENT.strip() in host.review.call_args.args[0].prompt
    publish = ("plan", "--resume", plan.id, "--publish")
    if drift:
        change_base(host, "policy.md", REVISED)
        host.prompt.return_value = False
        assert "left unchanged" in invoke(*publish, code=1)
        assert "network failure" in host.prompt.call_args.args[0]
        assert issue_file.read_bytes() == original
        host.prompt.return_value = True
        assert "Published" in invoke(*publish)
        accepted = next(iter(test_planning.saved(host).accepted.values()))
        assert accepted.requirements[0].content == REVISED
    else:
        assert "Published" in invoke(*publish)
        accepted = next(iter(test_planning.saved(host).accepted.values()))
        assert accepted.requirements == plan.tasks[0].requirements
        assert preview(host.root, accepted.task.task_id).requirements == accepted.requirements
        assert DOCUMENT.strip() not in issue_file.read_text()


def test_exclusions_apply_after_a_plan_was_saved(host: Host) -> None:
    change_base(host, "policy.md", DOCUMENT)
    link(host)
    invoke("plan", "--issue", "42", "--from", test_planning.file(host))
    plan = test_planning.saved(host)
    assert plan.requirements[0].content == DOCUMENT
    project = Registration(
        alias="mine",
        root=host.root,
        common_dir=host.root / ".git",
        exclude=Exclusions(paths=("policy.md",)),
    )
    personal.save_registry(Registry(projects=(project,)))
    saved = invoke("plan", "--resume", plan.id, "--json")
    assert "Only retry after a timeout" not in saved
    assert plan.requirements[0].version and plan.requirements[0].version in saved
    host.prompt.return_value = False
    blocked = invoke("plan", "--resume", plan.id, "--publish", code=1)
    assert "left unchanged" in blocked and "Only retry after a timeout" not in blocked
    assert "Excluded" in host.prompt.call_args.args[0]
    personal.save_registry(
        Registry(projects=(project.model_copy(update={"exclude": Exclusions(tasks=("42",))}),))
    )
    for args in (("plan", "--resume", plan.id, "--json"), ("implement", "42", "--preview")):
        message = invoke(*args, code=1)
        assert "excluded" in message and "policy.md" not in message
    assert not host.mutations


@pytest.mark.parametrize("later_edit", [False, True])
def test_post_merge_compares_the_verified_spec_update_and_detects_drift(
    host: Host, monkeypatch: pytest.MonkeyPatch, later_edit: bool
) -> None:
    change_base(host, "policy.md", DOCUMENT)
    link(host)
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    fake_writer(
        host.root,
        monkeypatch,
        f"echo clarified >> policy.md\necho ok > fix.py\n{SUBMIT} > ../first\n",
    )
    assert "Ready for review" in invoke("implement", "42")
    test_delivery_status.merge(host)
    if later_edit:
        saved = host.saved()
        assert saved.head
        git(host.root, "merge", "--ff-only", saved.head)
        change_base(host, "policy.md", REVISED)
        assert "changed requirements" in invoke("task", "close", "42", code=1)
        assert "state: closed" not in (host.root / "ISSUES.md").read_text()
    else:
        assert "Verified" in invoke("task", "close", "42")


def test_new_base_exclusion_withholds_a_saved_plan(host: Host) -> None:
    invoke("plan", "--issue", "42", "--from", test_planning.file(host))
    plan = test_planning.saved(host)
    change_base(host, ".wade.yml", test_delivery.CONFIG + "exclude: {tasks: ['42']}\n")
    out = invoke("plan", "--resume", plan.id, "--json", code=1)
    assert "excluded" in out and "Bound retries" not in out


def test_section_links_select_only_the_approved_markdown_section(host: Host) -> None:
    first = "# Service\n\n## Verify retries!\nOne attempt.\n\n### Example\n~~~\n## Fake\n~~~\n"
    change_base(host, "policy.md", first + "\n## Other work\n" + "x" * 150000)
    link(host, "PRD: policy.md#verify-retries")
    before = preview(host.root, "42")
    (ref,) = before.requirements
    assert ref.content.startswith("## Verify retries!") and "## Fake" in ref.content
    assert "Other work" not in ref.content and ref.version
    change_base(host, "policy.md", first + "\n## Other work\nNew context.")
    assert preview(host.root, "42").scope_digest == before.scope_digest
    change_base(host, "policy.md", first.replace("One attempt.", "Two attempts."))
    assert preview(host.root, "42").scope_digest != before.scope_digest
    change_base(host, "policy.md", "# A renamed section\nDo not send the whole text.")
    (latest,) = preview(host.root, "42").requirements
    assert latest.gap and "heading" in latest.gap and not latest.content


def test_spec_and_delivery_map_fit_the_same_brief(host: Host) -> None:
    change_base(host, "spec.md", "s" * 67000)
    change_base(host, "delivery.md", "d" * 26000)
    link(host, "PRD: spec.md\nSpec: delivery.md")
    documents = preview(host.root, "42").requirements
    assert [d.path.read_text() for d in documents if d.path] == ["s" * 67000, "d" * 26000]


def test_permalink_stays_on_its_original_commit_after_tip_moves(host: Host) -> None:
    change_base(host, "policy.md", DOCUMENT)
    pin = git(host.root, "rev-parse", "HEAD")
    link(host, f"[PRD](https://github.com/example/test/blob/{pin}/policy.md)")
    original = preview(host.root, "42")
    assert original.requirements[0].content == DOCUMENT
    change_base(host, "policy.md", REVISED)
    current = preview(host.root, "42")
    assert current.scope_digest == original.scope_digest
    git(host.root, "commit", "--allow-empty", "-m", "unpublished")
    local = git(host.root, "rev-parse", "HEAD")
    unmerged = f"PRD: https://github.com/example/test/blob/{local}/policy.md"
    assert requirements.read(host.root, current.target, unmerged)[0].gap
    unavailable = unmerged.replace(local, "1" * 40)
    (missing,) = requirements.read(host.root, current.target, unavailable)
    assert missing.gap and not missing.content


def test_linked_section_ends_at_a_managed_heading(host: Host) -> None:
    change_base(
        host,
        "AGENTS.md",
        "# Project\n\n## Rules\nOne call.\n\n<!-- wade:pointer:start -->\n"
        "## Git Workflow\nOther instructions.\n<!-- wade:pointer:end -->\n",
    )
    link(host, "PRD: AGENTS.md#rules")
    (doc,) = preview(host.root, "42").requirements
    assert "One call." in doc.content and "Other instructions" not in doc.content


def test_shared_document_is_sent_and_stored_once_for_the_whole_plan(host: Host) -> None:
    change_base(host, "policy.md", DOCUMENT)
    files = [
        test_planning.file(
            host, test_planning.PLAN.replace("Bound retries", title) + "\nPRD: policy.md\n", name
        )
        for title, name in (("Step A", "PLAN-a.md"), ("Step B", "PLAN-b.md"))
    ]
    invoke("plan", "--from", files[0], "--from", files[1])
    prompt = host.review.call_args.args[0].prompt
    assert prompt.count(DOCUMENT.strip()) == 1
    plan = test_planning.saved(host)
    assert "Published" in invoke("plan", "--resume", plan.id, "--publish")
    path = plan.common / ".wade" / "delivery" / "plans" / (plan.id + ".json")
    assert path.read_text().count("Only retry after a timeout.") == 1
    loaded = test_planning.saved(host)
    assert len(loaded.accepted) == 2
    for saved in loaded.accepted.values():
        assert saved.requirements[0].content == DOCUMENT
        assert preview(host.root, saved.task.task_id).requirements == saved.requirements
    data = json.loads(path.read_text())
    texts = data.pop("document_texts")
    path.write_text(json.dumps(data))
    restored = records.plan(plan.common, plan.id)
    assert restored
    for item in restored.tasks:
        (doc,) = item.requirements
        assert doc.path and doc.path.read_text() == DOCUMENT
    data["document_texts"] = dict.fromkeys(texts, REVISED)
    path.write_text(json.dumps(data))
    with pytest.raises(records.DeliveryError, match="Cannot read the saved plan"):
        records.plan(plan.common, plan.id)


def test_large_combined_plans_keep_their_files(host: Host) -> None:
    files = []
    for name in ("a", "b"):
        change_base(host, name + ".md", name * 60000)
        files.append(
            test_planning.file(host, test_planning.PLAN + f"\nPRD: {name}.md\n", f"PLAN-{name}.md")
        )
    invoke("plan", "--from", files[0], "--from", files[1])
    plan = test_planning.saved(host)
    assert host.review.called and not host.mutations
    for item in plan.tasks:
        (doc,) = item.requirements
        assert doc.path and doc.path.read_text() == doc.source[0] * 60000
        assert str(doc.path) in host.review.call_args.args[0].prompt


def test_fifth_link_supplies_a_path_to_the_selected_revision(host: Host) -> None:
    for i in range(5):
        change_base(host, f"policy-{i}.md", f"Original {i}")
    link(
        host,
        "## Requirements\n\n" + "\n".join(f"- [document {i}](policy-{i}.md)" for i in range(5)),
    )
    doc = preview(host.root, "42").requirements[4]
    (host.root / "policy-4.md").write_text("Uncommitted changes")
    assert doc.path and doc.path.read_text() == "Original 4"


def test_excluded_task_cannot_be_read_from_an_empty_draft(host: Host) -> None:
    invoke("plan", "--issue", "42", "--from", test_planning.file(host))
    invoke("plan", "--resume", test_planning.saved(host).id, "--publish", "--drafts")
    assert '"task_id": "42"' in invoke("resume", "--pr", "107", "--json")
    change_base(host, ".wade.yml", test_delivery.CONFIG + "exclude: {tasks: ['42']}\n")
    reply = invoke("resume", "--pr", "107", "--json", code=1)
    assert "excluded" in reply and '"task_id"' not in reply and "wade/42" not in reply
