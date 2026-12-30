"""The guided page for one task: its stages, and the actions that follow a published PR."""

from __future__ import annotations

import json
import shlex
import threading
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest

from tests.integration import test_delivery, test_delivery_status, test_pr_coordination
from tests.integration.delivery_project import fake_writer, git
from tests.integration.test_cockpit_actions import browser, execute, refresh, select
from tests.integration.test_delivery import SUBMIT, change_base, invoke, response
from tests.integration.test_feedback import Conversations, comment, point
from tests.integration.test_pr_coordination import GitHub, deliver
from wade.models.activity import Exclusions
from wade.models.cockpit import Guide, GuideRequest
from wade.models.job import Choice, Fact, FollowUp
from wade.providers import daily, published
from wade.providers import delivery as github
from wade.services import cockpit, cockpit_actions, jobs, personal
from wade.services.cockpit_server import CockpitServer
from wade.services.delivery import publication, records

host = test_delivery.host
site = test_pr_coordination.site
Act = Callable[..., str]


@pytest.fixture
def act(site: GitHub, monkeypatch: pytest.MonkeyPatch) -> Act:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)

    def run(kind: str, follow_up: FollowUp | None = None) -> str:
        view = cockpit.overview("client", offline=False, quota=None)
        click = select(view, kind).model_copy(update={"follow_up": follow_up})
        return execute(cockpit_actions.select(view, click))

    return run


def read(site: GitHub, *, offline: bool = False) -> Guide:
    view = cockpit.overview("client", offline=offline, quota=None)
    return cockpit.guide(view, GuideRequest(project="client", run=site.host.saved().id))


def live_view(site: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    """Today and the page of one PR read the same GitHub."""
    test_delivery_status.github_view(site.host, monkeypatch)
    inner = daily.run

    def run(args: list[str], **options: Any) -> Any:
        reply = inner(args, **options)
        body = json.loads(reply.stdout)
        repo = body["data"]["repository"]
        for row in (*repo["open"]["nodes"], *repo["ended"]["nodes"]):
            commit = {"oid": row["headRefOid"], "statusCheckRollup": {"state": site.ci}}
            row.update(
                title="Keep one retry",
                comments={"nodes": site.comments},
                reviews={
                    "nodes": [{"viewerDidAuthor": False, "url": "x", **r} for r in site.reviews]
                },
                reviewDecision=site.decision,
                mergeStateStatus=site.state,
                reviewThreads={"nodes": [], "pageInfo": {"hasNextPage": site.truncated}},
                commits={"nodes": [{"commit": commit}]},
            )
        reply.stdout = json.dumps(body)
        return reply

    monkeypatch.setattr(daily, "run", run)


def states(guide: Guide) -> dict[str, str]:
    return {step.label: step.state for step in guide.steps}


def test_guide_follows_the_pr_to_its_merge_and_cleanup(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    site.ci = "PENDING"
    guide = read(site)
    assert [step.label for step in guide.steps] == [
        *("Write", "Checks", "Review", "Pull request", "CI", "PR review", "Merge", "Clean up")
    ]
    found = states(guide)
    assert found["Pull request"] == "done" and found["CI"] == "active"
    assert found["PR review"] == "waiting" and found["Merge"] == "next"
    assert guide.headline == "CI is running"
    assert guide.pending and guide.offers == ("work",)
    [merge] = [step for step in guide.steps if step.label == "Merge"]
    assert "CI is still running." in merge.lines
    assert "Not ready to merge" in act("merge") and site.host.pull["state"] == "OPEN"

    site.ci = "SUCCESS"
    site.codex(site.head)
    guide = read(site)
    assert guide.offers == ("merge", "work") and not guide.pending
    assert states(guide)["PR review"] == "done"
    assert (guide.checks, guide.open_threads) == ("SUCCESS", 0)
    assert "Clean up only after the merge" in act("cleanup")
    site.host.prompt.reset_mock()
    site.host.prompt.side_effect = [True, False]
    assert "Kept the local checkout" in act("merge")
    assert site.host.prompt.call_args_list[0].args[0].startswith("Merge https://")
    guide = read(site)
    assert guide.state == "merged" and guide.offers == ("cleanup",)
    found = states(guide)
    assert found["CI"] == found["PR review"] == found["Merge"] == "done"
    assert found["Clean up"] == "waiting"

    site.host.prompt.side_effect = None
    assert "Removed the clean" in act("cleanup")
    assert not run.checkout.exists()


def test_review_request_is_offered_only_while_one_is_outstanding(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.host.prompt.side_effect = lambda text, *_: not text.startswith("Request")
    deliver(site, monkeypatch)
    assert not site.requests
    guide = read(site)
    assert guide.offers == ("review", "work")
    site.host.prompt.side_effect = None
    assert "Requested codex" in act("review")
    assert len(site.requests) == 1
    assert "review" not in read(site).offers


def test_a_comment_is_not_an_approval(site: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    rules = test_delivery.CONFIG + "recipes: {defaults: {pr_review: false}}\n"
    change_base(site.host, ".wade.yml", rules)
    fake_writer(site.host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../first\n")
    invoke("implement", "42")
    detail = {step.label: step.detail for step in read(site).steps}
    assert detail["PR review"] == "Not required"
    site.review("teammate", site.head, "COMMENTED")
    detail = {step.label: step.detail for step in read(site).steps}
    assert detail["PR review"] == "Not required"
    site.review("teammate", site.head)
    detail = {step.label: step.detail for step in read(site).steps}
    assert detail["PR review"] == "Approved"


def test_update_merges_the_base_and_rechecks_without_a_writer(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = deliver(site, monkeypatch)
    assert "update" not in read(site).offers
    change_base(site.host, "other.py", "from a teammate")
    assert "update" in read(site).offers
    fake_writer(site.host.root, monkeypatch, "touch ../unexpected\n")
    site.host.prompt.reset_mock()
    assert "/pull/107" in act("update")
    asked = site.host.prompt.call_args_list[0].args[0]
    assert "Merge the latest integration first" in asked and "only for repairs" in asked
    run = site.host.saved()
    assert run.id != first.id and run.pr == first.pr and run.update_only
    assert run.phase == "published" and run.head == site.head != first.head
    assert git(run.checkout, "show", "HEAD:other.py") == "from a teammate"
    assert run.checks and {check.head for check in run.checks} == {run.head}
    assert not (run.checkout.parent / "unexpected").exists()
    assert "update" not in read(site).offers


def test_a_conflicting_base_waits_for_the_developer_before_a_writer(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver(site, monkeypatch)
    delivered = site.head
    change_base(site.host, "fix.py", "another fix")
    site.state = "DIRTY"
    assert read(site).offers[0] == "update"
    assert "conflicts in fix.py" in act("update")
    run = site.host.saved()
    assert run.phase == "parked" and site.head == delivered
    guide = read(site)
    assert "conflicts in fix.py" in guide.notes[0] and states(guide)["Write"] == "done"

    script = f"echo both > fix.py\ngit add fix.py\n{SUBMIT} > ../second\n"
    fake_writer(site.host.root, monkeypatch, script)
    site.host.prompt.reset_mock()
    assert "/pull/107" in act("task")
    assert "resolve the merge conflicts in fix.py" in site.host.prompt.call_args_list[0].args[0]
    run = site.host.saved()
    assert run.phase == "published" and run.head == site.head
    assert git(run.checkout, "show", "HEAD:fix.py") == "both"
    assert len(git(run.checkout, "rev-list", "--parents", "-1", "HEAD").split()) == 3


def test_a_failed_check_after_an_update_goes_to_a_writer(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver(site, monkeypatch)
    rules = git(site.host.root, "show", "origin/integration:.wade.yml")
    checks = rules.replace(test_delivery.CHECK, "test ! -e other.py")
    change_base(site.host, ".wade.yml", checks)
    change_base(site.host, "other.py", "from a teammate")
    script = f"git rm -q other.py\n{SUBMIT} > ../repaired\n"
    fake_writer(site.host.root, monkeypatch, script)
    site.host.prompt.reset_mock()
    message = act("update")
    asked = [call.args[0] for call in site.host.prompt.call_args_list]
    assert "Start a writer only for repairs" in asked[0], message
    run = site.host.saved()
    assert run.repairs == 1 and run.phase == "published" and run.head == site.head
    assert not (run.checkout / "other.py").exists()


@pytest.mark.parametrize("moment", ["review", "push"])
def test_an_update_never_marks_a_draft_ready(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch, moment: str
) -> None:
    first = deliver(site, monkeypatch)
    change_base(site.host, "other.py", "from a teammate")
    review, push = site.host.review.side_effect, publication._push

    def draft(*_: object) -> object:
        site.host.pull["isDraft"] = True
        return response(test_delivery.PASS)

    def pushed(*args: Any, **kwargs: Any) -> None:
        push(*args, **kwargs)
        site.host.pull["isDraft"] = True

    if moment == "review":
        site.host.review.side_effect = draft
    else:
        monkeypatch.setattr(publication, "_push", pushed)
    assert "now a draft" in act("update")
    monkeypatch.setattr(publication, "_push", push)
    run = site.host.saved()
    assert run.id != first.id and run.phase == "parked" and run.retry_closing
    assert site.host.pull["isDraft"] and (site.head == first.head) == (moment == "review")

    site.host.review.side_effect = review
    site.host.pull["isDraft"] = False
    assert "/pull/107" in act("task")  # Resume retries the same candidate without a writer.
    assert site.host.saved().id == run.id and site.head == site.host.saved().head
    site.host.pull["isDraft"] = True
    assert "update" not in read(site).offers
    assert "ready" in invoke("resume", "--pr", "107", "--update", code=1)


def test_cli_offers_the_same_update(site: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    first = deliver(site, monkeypatch)
    change_base(site.host, "other.py", "from a teammate")
    for extra in (("--work", "More"), ("--offline",), ("--json",)):
        invoke("resume", "--pr", "107", "--update", *extra, code=2)
    invoke("resume", "--update", code=2)
    assert "/pull/107" in invoke("resume", "--pr", "107", "--update")
    assert site.host.saved().id != first.id


def test_steps_follow_a_repair_and_a_parked_run(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    failing = test_delivery.CONFIG.replace(test_delivery.CHECK, "test -e missing.py")
    change_base(site.host, ".wade.yml", failing)
    fake_writer(site.host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../first || true\n")
    assert "parked" in invoke("implement", "42")
    guide = read(site)
    assert states(guide) | {"Write": "waiting", "Checks": "failed"} == states(guide)
    [checks] = [step for step in guide.steps if step.label == "Checks"]
    assert checks.detail == "0 of 1 passed" and "failed" in checks.lines[0]
    assert guide.notes and not guide.offers and guide.state is None


def test_guide_reads_only_visible_runs_and_survives_a_silent_github(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    selected = {"project": "client", "run": run.id}
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        assert tab.post("/api/guide", json=selected).status_code == 409
        kinds = refresh(tab)
        assert {"merge", "review", "update", "cleanup"} <= set(kinds) and "task" not in kinds
        assert tab.post("/api/guide", json=selected).json()["state"] == "open"
        for wrong in (
            {**selected, "run": "0" * 32},
            {**selected, "project": "other"},
            {**selected, "path": str(run.checkout)},
        ):
            assert tab.post("/api/guide", json=wrong).status_code == 400
        # Without a developer at a terminal the page hands over the exact command.
        ui.launches = False
        shown = tab.post("/api/action", json={"id": kinds["update"]}).json()
        assert shown["command"] == "wade resume --update --repo client --pr 107"
        with monkeypatch.context() as context:

            def silent(*_: object) -> None:
                raise OSError("PRIVATE")

            context.setattr(published, "inspect", silent)
            guide = tab.post("/api/guide", json=selected).json()
            assert guide["pending"]  # Keep asking. The next reading can succeed.
            assert "GitHub did not answer" in guide["notes"][0] and "PRIVATE" not in str(guide)
            assert guide["steps"][-1]["state"] == "next" and not guide["offers"]
        with monkeypatch.context() as context:
            # Newer than the view this page still shows.
            context.setattr(personal, "exclusions", lambda _: Exclusions(tasks=("42",)))
            assert tab.post("/api/guide", json=selected).status_code == 400
        # A second click on the same action joins it. Another action waits for it to end.
        ui.launches = True
        monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
        monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())
        one = tab.post("/api/action", json={"id": kinds["review"]}).json()["job"]
        assert tab.post("/api/action", json={"id": kinds["review"]}).json()["job"] == one
        waits = tab.post("/api/action", json={"id": kinds["merge"]}).json()
        assert waits["refused"] and "Request review. Finish it first" in waits["message"]
        assert not waits["job"]
        assert ui.view
        [card] = [c for c in ui.view.cards if any(row.delivery for row in c.work.local)]
        # Its own instructions would be lost, so a follow-up waits instead.
        follow = {"id": kinds["work"], "follow_up": {"text": "Cover the empty case"}}
        waits = tab.post("/api/action", json=follow).json()
        assert waits["refused"] and "Another action" in waits["message"] and not waits["job"]
        [job] = tab.post("/api/jobs", json={}).json()["jobs"]
        assert job["work"] == card.key and "/" not in card.key
        # Records without a newer field stay readable after a downgrade.
        assert "follow_up" not in (run.common / f".wade/delivery/jobs/{one}.json").read_text()
    assert read(site, offline=True).state is None


@pytest.fixture
def talk(site: GitHub, monkeypatch: pytest.MonkeyPatch) -> Conversations:
    """A delivered PR with three open threads from a reviewer."""
    deliver(site, monkeypatch)
    talk = Conversations(site.host)
    talk.items = [point(1), point(2), point(3)]
    site.threads = talk.items

    def answer(args: list[str], *, input_text: str, timeout: int) -> Mock:
        own = ("commentsAfter", "resolveReviewThread(", "addPullRequestReviewThreadReply(")
        full = any(name in input_text for name in own)
        source = talk.request if full else site
        return source(args, input_text=input_text, timeout=timeout)

    monkeypatch.setattr(github, "run", answer)
    site.host.prompt.reset_mock()
    return talk


def test_chosen_feedback_reaches_the_writer_and_resolves_only_allowed_threads(
    site: GitHub, talk: Conversations, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = site.host.saved()
    selected = GuideRequest(project="client", run=first.id)
    view = cockpit.overview("client", offline=False, quota=None)
    assert cockpit.guide(view, selected).offers[-2:] == ("feedback", "work")
    found = cockpit.findings(view, selected)
    assert [item.id for item in found.items] == ["T1", "T2", "T3"]
    assert not found.remaining and not found.reviewers  # The one round is spent.
    assert "saved" not in found.model_dump_json()
    one, two, _ = found.items
    note = "Reset the count.\nKeep {the} test."
    chosen = (
        Choice(id=one.id, revision=one.revision, note=note, resolve=True),
        Choice(id=two.id, revision=two.revision),
    )
    follow = FollowUp(head=found.head, findings=chosen)

    # The job repeats the check. A reply that arrived meanwhile needs reading first.
    talk.items[1]["comments"]["nodes"].append(comment(9))
    assert "Read the new replies first" in act("feedback", follow)
    talk.items[1]["comments"]["nodes"].pop()
    assert "PR changed" in act("feedback", follow.model_copy(update={"head": "0" * 40}))
    site.host.prompt.assert_not_called()

    fake_writer(
        site.host.root,
        monkeypatch,
        f"""
printf '%s' "$*" > ../prompt
echo corrected > fix.py
{SUBMIT} --fixed '1=covered' --fixed '2=covered' > ../answer
""",
    )
    shown: list[Fact] = []
    monkeypatch.setattr(jobs, "show", lambda facts, stages=(): shown.extend(facts))
    message = act("feedback", follow)
    asked = site.host.prompt.call_args_list[0].args[0]
    assert "Investigate 2 selected findings" in asked and "threads 1." in asked
    # The question sits beside the numbered findings and nothing that was left out.
    assert shown[0].label == "Findings" and shown[0].value.splitlines() == [
        "1. reviewer: Check case 1 · fix.py · resolve the thread after a verified fix",
        "   Your note: Reset the count.",
        "   Your note: Keep {the} test.",
        "2. reviewer: Check case 2 · fix.py",
    ]
    prompt = (site.host.root.parent / "prompt").read_text()
    boundary = prompt.index("Everything below this line comes from the review.")
    assert prompt.index("[1] " + note) < boundary < prompt.index("Check case 1")
    assert "Check case 3" not in prompt and "/pull/107" in message
    run = site.host.saved()
    assert run.id != first.id and run.phase == "published" and run.head == site.head
    assert talk.writes == ["T1"] and "resolved" in message
    assert run.feedback and run.feedback.outcomes == {"T1": "resolved", "T2": "open"}
    assert run.feedback.notes == {"T1": note}


def test_more_work_continues_the_pr_in_the_developers_words(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = deliver(site, monkeypatch)
    fake_writer(
        site.host.root,
        monkeypatch,
        f"printf '%s' \"$*\" > ../prompt\necho more >> fix.py\n{SUBMIT} > ../answer\n",
    )
    shown: list[Fact] = []
    monkeypatch.setattr(jobs, "show", lambda facts, stages=(): shown.extend(facts))
    text = "Cover the empty case\nand the last one"
    assert "/pull/107" in act("work", FollowUp(text=text))
    assert shown[0] == Fact(label="Your request", value=text)
    run = site.host.saved()
    assert run.id != first.id and run.pr == first.pr and run.head == site.head != first.head
    assert "Cover the empty case" in (site.host.root.parent / "prompt").read_text()


def test_a_follow_up_never_passes_for_another_delivery(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = deliver(site, monkeypatch)

    def meanwhile(*_: object) -> bool:
        # A terminal continues the same PR while this page waits for an answer.
        other = site.host.saved().model_copy(update={"id": "0" * 32, "phase": "writing"})
        records.claim(other)
        return True

    site.host.prompt.side_effect = meanwhile
    message = act("work", FollowUp(text="Cover the empty case"))
    assert "Your request was not sent" in message and first.branch in message
    assert len(records.history(first.common)) == 2


def test_an_answer_about_a_draft_ends_with_that_draft(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver(site, monkeypatch)
    fake_writer(site.host.root, monkeypatch, f"echo more >> fix.py\n{SUBMIT} > ../answer\n")

    def review(*_: object) -> object:
        site.host.pull["isDraft"] = True
        return response(test_delivery.PASS)

    site.host.review.side_effect = review
    assert "is now a draft. Mark it ready" in act("work", FollowUp(text="Cover the empty case"))
    push = publication._push

    def pushed(*args: Any, **kwargs: Any) -> None:
        push(*args, **kwargs)
        site.host.pull["isDraft"] = True  # Paused again after someone marked it ready.

    def ready(*_: object) -> bool:
        site.host.pull["isDraft"] = False
        return True

    monkeypatch.setattr(publication, "_push", pushed)
    site.host.prompt.side_effect = ready
    assert "is now a draft. Mark it ready" in act("task")
    assert site.host.pull["isDraft"] and site.host.saved().phase == "decision"


@pytest.mark.parametrize("before", [True, False])
def test_more_work_never_marks_a_draft_ready_unasked(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch, before: bool
) -> None:
    deliver(site, monkeypatch)
    fake_writer(
        site.host.root,
        monkeypatch,
        f"echo more >> fix.py\n{SUBMIT} > ../answer\n",
    )
    site.host.pull["isDraft"] = before

    def review(*_: object) -> object:
        site.host.pull["isDraft"] = True  # A teammate can pause the PR while WADE works.
        return response(test_delivery.PASS)

    site.host.review.side_effect = review
    site.host.prompt.reset_mock()
    message = act("work", FollowUp(text="Cover the empty case"))
    [asked] = [call.args[0] for call in site.host.prompt.call_args_list]
    assert ("Mark the PR ready after checks" in asked) == before
    if before:
        assert "/pull/107" in message and not site.host.pull["isDraft"]
        return
    # The browser job keeps this question open. Until it is answered, the PR stays a draft.
    assert "is now a draft. Mark it ready" in message
    assert site.host.pull["isDraft"] and site.host.saved().phase == "decision"
    assert "/pull/107" in act("task")
    assert "is now a draft" in site.host.prompt.call_args.args[0]
    assert site.host.saved().phase == "published" and not site.host.pull["isDraft"]


def test_feedback_belongs_to_the_delivered_pr(
    site: GitHub, talk: Conversations, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = site.host.saved()
    selected = GuideRequest(project="client", run=run.id)
    view = cockpit.overview("client", offline=False, quota=None)
    assert cockpit.findings(view, selected).items
    # Another PR can answer to the same number after the remote changes.
    original = site.host.pull["id"]
    site.host.pull["id"] = "replacement"
    with pytest.raises(personal.PersonalError, match="Refresh"):
        cockpit.findings(view, selected)
    site.host.pull["id"] = original

    # A reply during the resolution leaves a closed thread that needs another look.
    [item, *_] = cockpit.findings(view, selected).items
    fake_writer(
        site.host.root,
        monkeypatch,
        f"echo corrected > fix.py\n{SUBMIT} --fixed '1=covered' > ../answer\n",
    )
    talk.race = "during"
    chosen = (Choice(id=item.id, revision=item.revision, resolve=True),)
    head = site.head
    assert "changed" in act("feedback", FollowUp(head=head, findings=chosen))
    for thread in talk.items:
        thread["isResolved"] = True
    talk.race = ""
    assert "feedback" in read(site).offers
    view = cockpit.overview("client", offline=False, quota=None)
    latest = GuideRequest(project="client", run=site.host.saved().id)
    [again] = cockpit.findings(view, latest).items
    assert again.id == item.id and again.resolved


def test_a_review_summary_can_request_changes_without_a_thread(
    site: GitHub, act: Act, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver(site, monkeypatch)
    site.review("teammate", site.head, "CHANGES_REQUESTED")
    guide = read(site)
    [merge] = [step for step in guide.steps if step.label == "Merge"]
    assert "Read the review on GitHub" in " ".join(merge.lines)
    assert "feedback" not in guide.offers and "work" in guide.offers


def test_follow_ups_need_their_own_choice(
    site: GitHub, talk: Conversations, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    finding = {"id": "T1", "revision": "x"}
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        kinds = refresh(tab)
        for kind, extra in (
            ("feedback", None),
            ("feedback", {"text": "Something else"}),
            ("feedback", {"findings": []}),
            ("work", {"findings": [finding]}),
            ("work", {"text": ""}),
            ("merge", {"text": "And merge"}),
            ("work", {"text": "Go", "approved": True}),
        ):
            click = {"id": kinds[kind], "follow_up": extra}
            assert tab.post("/api/action", json=click).status_code == 400, (kind, extra)
        long = "Explain this. " * 2000
        ui.launches = False
        click = {"id": kinds["work"], "follow_up": {"text": long}}
        shown = tab.post("/api/action", json=click).json()
        assert shlex.split(shown["command"])[:4] == ["wade", "resume", "--work", long]
        click = {"id": kinds["feedback"], "follow_up": {"head": site.head, "findings": [finding]}}
        shown = tab.post("/api/action", json=click).json()
        assert "review request again there" in shown["message"] and "--edit" in shown["command"]
        selected = {"project": "client", "run": site.host.saved().id}
        page = tab.post("/api/feedback", json=selected).json()
        assert len(page["items"]) == 3 and page["head"] == site.head
        assert tab.post("/api/feedback", json={**selected, "run": "0" * 32}).status_code == 400


def test_the_page_and_today_give_the_same_reason(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    live_view(site, monkeypatch)
    run = deliver(site, monkeypatch)
    before = cockpit.overview("client", offline=False, quota=None)

    def reasons() -> tuple[str, str]:
        """An older view that reads one PR again, then a complete refresh."""
        guide = cockpit.guide(before, GuideRequest(project="client", run=run.id))
        today = cockpit.overview("client", offline=False, quota=None)
        [card] = [c for c in today.cards if c.work.pulls]
        assert guide.action and card.action and guide.waiting_for == card.work.waiting_for
        assert guide.action.actionable == card.action.actionable
        return guide.action.reason, card.action.reason

    assert reasons() == ("Waiting for review from codex",) * 2
    site.codex(site.head)
    assert reasons() == ("PR #107 is ready to merge",) * 2
    site.review("teammate", site.head, "CHANGES_REQUESTED")
    site.decision = "APPROVED"  # Another reviewer's approval satisfies GitHub's own rule.
    assert "ready to merge" not in " ".join(reasons())
    site.reviews.clear()
    site.decision = None
    site.truncated = True  # A later page can hold an open thread.
    assert "ready to merge" not in " ".join(reasons())
    site.truncated = False
    assert reasons() == ("PR #107 is ready to merge",) * 2
    site.state = "BLOCKED"
    assert reasons() == ("Open task",) * 2
    site.ci = "FAILURE"
    assert reasons() == ("Checks failed on PR #107",) * 2
    test_delivery_status.merge(site.host)
    guide = cockpit.guide(before, GuideRequest(project="client", run=run.id))
    assert guide.state == "merged" and guide.action is None  # The page reads everything again.


def test_one_tab_keeps_working_while_another_refreshes(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    selected = {"project": "client", "run": deliver(site, monkeypatch).id}
    reading, finish = threading.Event(), threading.Event()
    overview = cockpit.overview

    def slow(*args: Any, **options: Any) -> Any:
        reading.set()
        assert finish.wait(30)
        return overview(*args, **options)

    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        monkeypatch.setattr(cockpit, "overview", slow)
        other = threading.Thread(target=refresh, args=(tab,))
        other.start()
        try:
            assert reading.wait(30)
            assert tab.post("/api/guide", json=selected).json()["state"] == "open"
        finally:
            finish.set()
            other.join()
        monkeypatch.setattr(cockpit, "overview", Mock(side_effect=ValueError))
        assert tab.post("/api/today").status_code == 400
        assert tab.post("/api/guide", json=selected).json()["state"] == "open"
