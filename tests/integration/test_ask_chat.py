"""Native chat uses real scoped evidence. Only the read-only model is a stand-in."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.ai_tools import AbstractAITool, account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, QuotaWindow, UsageStatus

from tests.integration import test_daily
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli
from wade.git.scope import visible_patch
from wade.services import ask_chat, ask_worktree, jobs, personal, repo_groups
from wade.services.cockpit_server import CockpitServer

project = test_daily.project
TURN = {
    "id": "1" * 32,
    "action": "send",
    "choice": {"tool": "claude"},
    "page": {"name": "Settings", "project": "demo"},
    "question": "What is blocking release?",
}
DRAFT = {"project": "demo", "title": "Theme resets", "body": "Keep the theme.", "labels": ["bug"]}


def reply(**fields: object) -> api.AskResult:
    data = {"answer": "Start with 007.", "references": [], "draft": None, "lookup": None}
    return api.AskResult(
        status=api.AskStatus.SUCCEEDED,
        duration_seconds=1,
        delivery="prompt",
        provenance=api.CliProvenance(tool=AIToolID.CLAUDE),
        output=api.JsonOutput(value={**data, **fields}),
    )


@pytest.fixture(autouse=True)
def setup(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "tasks.md").write_text(
        "## #007 Fix retries\n\nOnly after timeout.\n\n## #008 Hidden\n\nConfidential.\n"
    )
    cli(
        "repo",
        "add",
        "--as",
        "demo",
        "--provider",
        "markdown",
        "--tasks-file",
        "tasks.md",
        "--exclude-task",
        "008",
    )
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    monkeypatch.setattr(api, "ask", Mock(side_effect=AssertionError("unexpected provider call")))


def test_worktree_patch_window_keeps_file_replacements_and_filters_descendants(
    project: Path,
) -> None:
    git = test_daily.git
    source = project / "example"
    source.write_text("old\n")
    git("add", "example")
    git("commit", "-qm", "Original file")
    source.unlink()
    source.mkdir()
    (source / "new.txt").write_text("new\n" * 10000)
    (project / "unrelated").write_text("other\n")
    git("add", "example", "unrelated")
    names, full, partial = visible_patch(project, ("--cached",), bool, set(), path="example")
    assert not partial and names == ["example", "example/new.txt"]
    assert b"-old" in full and b"+new" in full and b"+other" not in full
    _, excerpt, _ = visible_patch(
        project, ("--cached",), bool, set(), path="example", window=(8100, 8192)
    )
    assert excerpt == full[8100:16292] and len(excerpt) == 8192
    (source / "private.txt").write_text("secret\n")
    git("add", "example")
    names, filtered, partial = visible_patch(
        project, ("--cached",), lambda name: name != "example/private.txt", set(), path="example"
    )
    assert partial and names == ["example/new.txt"] and b"secret" not in filtered
    (project / "binary").write_bytes(b"\0binary")
    git("add", "binary")
    _, _, partial = visible_patch(project, ("--cached",), bool, set(), window=(8100, 8192))
    assert partial  # A later page must still report the earlier binary change.


def test_worktree_excerpts_mask_credentials_across_byte_boundaries(project: Path) -> None:
    path = project / "example"
    for size in (2048, 8192):
        path.write_bytes(b"." * (size - 6) + b"ghp_example_private_value\nnext")
        first = ask_worktree._file(project, path.name, 0, size)
        following = ask_worktree._file(project, path.name, size, size)
        assert first and first[1] and first[0].endswith("******")
        assert following and not following[1] and following[0].endswith("\nnext")
        assert "private" not in following[0]
        assert ask_worktree._file(project, path.name, size + 2, 4) == ("****", True)
    path.write_text("abc🌎xyz")
    first = ask_worktree._file(project, path.name, 0, 5)
    following = ask_worktree._file(project, path.name, 5, 5)
    assert first == ("abc🌎", True) and following == ("xyz", False)
    path.write_bytes(b"\0" + b"." * 18000 + b"binary tail")
    assert ask_worktree._file(project, path.name, 18001, 64) is None


def test_attached_worktree_reads_the_selected_checkout_and_only_visible_files(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git = test_daily.git
    git("branch", "-M", "main")
    (project / ".wade.yml").write_text("exclude:\n  paths: ['private/**']\n")
    (project / "common.py").write_text("def retry_limit(): return 42\n")
    (project / "private").mkdir()
    (project / "private/moved").write_text("sensitive_retry = 8\n")
    (project / ".gitignore").write_text("ignored\n")
    (project / "private/across").write_text("across_retry = 9\n")
    git("add", ".gitignore", "common.py", "private")
    git("commit", "-qm", "Library")
    base = git("rev-parse", "HEAD")
    tree = project.parent / "feature"
    git("worktree", "add", "-qb", "feature/V6", str(tree))
    (project / "common.py").write_text("wrong checkout\n")
    monkeypatch.chdir(tree)
    cli("link", "007")
    (tree / "retry.py").write_text("committed_retry = 1\n")
    git("mv", "private/moved", "moved.py")
    (tree / "private/data").write_text("hidden_retry = 99\n")
    git("rm", "-q", "private/across")
    git("add", "retry.py", "private")
    git("commit", "-qm", "Start")
    (tree / "across.py").write_text("across_retry = 9\n")
    git("add", "across.py")
    git("mv", "moved.py", "again.py")
    (tree / "retry.py").write_text("staged_retry = 2\n")
    git("add", "retry.py")
    (tree / "retry.py").write_text("unstaged_retry = 3\n")
    (tree / "check.py").write_text("new_retry = 4\n")
    (tree / "ignored").write_text("ignored_retry = 5\n")
    (tree / ".env").write_text("env_retry = 6\n")
    (tree / "link").symlink_to(project / "common.py")
    (tree / "tasks.md").write_text("private_retry = 7\n")
    (tree / "example.txt").write_text("ghp_privatecredential\n")
    cli("park")
    before = git("status", "--porcelain")
    ask = Mock(
        side_effect=[
            reply(
                files=[
                    {"kind": "search", "value": "retry", "start": 1},
                    {"kind": "list", "value": "", "start": 1},
                    {"kind": "read", "value": "link", "start": 1},
                    {"kind": "read", "value": "../repo/common.py", "start": 1},
                ]
            ),
            reply(
                files=[
                    {"kind": "read", "value": "common.py", "start": 1},
                    {"kind": "diff", "value": "retry.py", "start": 1},
                    {"kind": "search", "value": "privatecred", "start": 1},
                    {"kind": "read", "value": "example.txt", "start": 5},
                ],
                lookup={"project": "demo", "task": "007"},
            ),
            reply(),
        ]
    )
    monkeypatch.setattr(api, "ask", ask)
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        cards = tab.post("/api/today").raise_for_status().json()["cards"]
        [card] = [c for c in cards if c["work"]["task"] and c["work"]["local"]]
        page = {
            "name": "Work",
            "project": "demo",
            "work": [card["key"]],
            "checkout": card["checkouts"][0],
        }
        tab.post("/api/chat", json=TURN | {"page": page}).raise_for_status()
    first, second, last = [call.args[0] for call in ask.call_args_list]
    assert all(0 < request.timeout_seconds <= 180 for request in (first, second, last))
    facts = json.loads(first.prompt.splitlines()[-1])
    assert facts["page"]["task"] == "007"
    proof = facts["worktree"]
    assert proof["branch"] == "feature/V6" and proof["merge_base"] == base
    assert "+committed_retry" in proof["committed"]["patch"]
    assert "+staged_retry" in proof["staged"]["patch"]
    assert "+unstaged_retry" in proof["unstaged"]["patch"]
    assert "new_retry" in proof["untracked"]["check.py"]
    assert "retry_limit" not in first.prompt and "retry_limit" in second.prompt
    assert second.prompt.count('"Unavailable"') == 2
    assert "Only after timeout" in last.prompt and "def retry_limit()" in last.prompt
    results = json.loads(last.prompt.split("\nWorktree results ")[-1].splitlines()[0])
    assert results[1]["result"]["committed"]["partial"] is False
    assert results[2]["result"]["matches"] == []
    assert results[3]["result"]["text"].strip() == "*" * len("privatecredential")
    for request in (first, second, last):
        assert not request.readable_dirs and not request.workspace.path.exists()
        assert str(project.parent) not in request.prompt
        for hidden in (
            "hidden_retry",
            "privatecredential",
            "sensitive_retry",
            "across_retry",
            "across.py",
            "again.py",
            "moved.py",
            "ignored_retry",
            "private_retry",
            "wrong checkout",
            "env_retry",
            "Confidential",
        ):
            assert hidden not in request.prompt
    assert before == git("status", "--porcelain")
    assert "staged_retry" not in test_daily.files()


@pytest.mark.parametrize("change", ["branch", "head", "origin", "exclusions", "rename"])
def test_chat_rejects_stale_or_mismatched_worktrees(
    project: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    if change == "rename":
        (project / ".env").write_text("hidden in the original checkout\n")
        test_daily.git("add", "-f", ".env")
        test_daily.git("commit", "-qm", "Fixture for an excluded move")
    cli("link", "007")
    cli("park")
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        cards = tab.post("/api/today").raise_for_status().json()["cards"]
        [card] = [c for c in cards if c["work"]["local"]]
        page = {
            "name": "Work",
            "project": "demo",
            "work": [card["key"]],
            "checkout": card["checkouts"][0],
        }
        for wrong in (
            {"work": []},
            {"checkout": "a" * 16},
            {"checkout": str(project)},
            {"name": "Settings"},
        ):
            assert tab.post("/api/chat", json=TURN | {"page": page | wrong}).status_code == 400

        def switch(*args: object, **kwargs: object) -> api.AskResult:
            if change == "branch":
                test_daily.git("switch", "-qc", "other")
            elif change == "head":
                test_daily.git("commit", "--allow-empty", "-qm", "New tip")
            elif change == "origin":
                test_daily.git("remote", "add", "origin", test_daily.ORIGIN)
            elif change == "rename":
                test_daily.git("mv", ".env", "moved.txt")
                return reply(files=[{"kind": "read", "value": "moved.txt", "start": 1}])
            else:
                (project / ".wade.yml").write_text("exclude:\n  paths: ['README.md']\n")
            return reply(files=[{"kind": "read", "value": "README.md", "start": 1}])

        ask = Mock(side_effect=switch)
        monkeypatch.setattr(api, "ask", ask)
        # A fresh turn can use newly filtered evidence if the checkout identity still matches.
        for _ in range(1 if change in {"exclusions", "rename"} else 2):
            result = tab.post("/api/chat", json=TURN | {"page": page})
            assert result.status_code == 400 and "worktree" in result.json()["message"]
        ask.assert_called_once()


def test_chat_distinguishes_saved_github_coverage_from_connectivity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_daily.git("remote", "add", "origin", test_daily.ORIGIN)
    read = test_daily.github(monkeypatch, [], more=("open",))
    ask = Mock(return_value=reply())
    monkeypatch.setattr(api, "ask", ask)
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True

        def coverage() -> dict[str, object]:
            tab.post("/api/chat", json=TURN).raise_for_status()
            facts = json.loads(ask.call_args.args[0].prompt.splitlines()[-1])
            [github] = [r for r in facts["today"]["coverage"] if r["source"] == "github"]
            return github

        missing = coverage()
        assert missing["state"] == "unavailable" and missing["gaps"] == ["no saved observation"]
        read.assert_not_called()
        tab.post("/api/today").raise_for_status()
        read.reset_mock()
        saved = coverage()
        assert saved["state"] == "cached" and saved["at"]
        assert saved["gaps"] and "offline" not in str(saved["gaps"])
        read.assert_not_called()
        read.side_effect = TimeoutError("PRIVATE")
        tab.post("/api/today").raise_for_status()
        read.reset_mock()
        failed = coverage()
        assert failed["at"] == saved["at"] and "refresh timed out" in str(failed["gaps"])
        assert "PRIVATE" not in str(failed)
        read.assert_not_called()


def test_native_conversation_is_read_only_and_shows_only_real_references(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ask = Mock(return_value=reply(draft=DRAFT, references=[0, -1, 0, 40]))
    usage = Mock()
    monkeypatch.setattr(api, "ask", ask)
    monkeypatch.setattr(api, "record_usage_attempt", usage)
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        settings = tab.post("/api/ask", json={"action": "read"}).json()
        assert settings["chat_tools"] == ["claude"]
        cards = tab.post("/api/today").raise_for_status().json()["cards"]
        payload = TURN | {
            "history": [{"question": "What next?", "answer": "Fix it."}],
            "draft": DRAFT,
            "question": "Make the draft shorter.",
        }
        result = tab.post("/api/chat", json=payload).raise_for_status().json()
        assert result["draft"] == DRAFT and result["answer"] == "Start with 007."
        [ref] = result["references"]
        assert ref["work"] == cards[0]["key"] and ref["project"] == "demo"
        request = ask.call_args.args[0]
        assert request.backend.tool == "claude" and request.response_schema
        assert request.require_blocked == {
            api.RestrictionChannel.FILE_EDITS,
            api.RestrictionChannel.SHELL_WRITES,
        }
        assert not request.workspace.path.exists()
        assert "Make the draft shorter." in request.prompt and "What next?" in request.prompt
        assert "Settings" in request.prompt and "Theme resets" in request.prompt
        assert "Fix retries" in request.prompt and "Only after timeout" not in request.prompt
        assert str(project) not in request.prompt and "Hidden" not in request.prompt
        assert usage.call_args.args[0].workflow == "wade.ask_chat"
        assert "Make the draft shorter" not in test_daily.files()
        assert "Theme resets" not in (project / "tasks.md").read_text()
        assert not jobs.history([Path.home()])


@pytest.mark.parametrize(
    "alias,task,expected",
    [
        ("demo", "007", "Only after timeout."),
        ("demo", "008", "unavailable or excluded"),
        ("demo", None, '"open": [["007", "Fix retries"]], "truncated": false'),
        ("other", "007", "Outside the available scope"),
    ],
)
def test_native_lookup_is_bounded_and_honors_project_and_task_exclusions(
    monkeypatch: pytest.MonkeyPatch, alias: str, task: str | None, expected: str
) -> None:
    ask = Mock(
        side_effect=[
            reply(lookup={"project": alias, "task": task}),
            reply(draft={**DRAFT, "project": "other"}),
        ]
    )
    monkeypatch.setattr(api, "ask", ask)
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        data = tab.post("/api/chat", json=TURN).raise_for_status().json()
        assert data["draft"]["project"] is None
    assert ask.call_count == 2
    prompt = ask.call_args.args[0].prompt
    assert expected in prompt and "Confidential" not in prompt


def test_advice_can_weigh_account_limits_against_the_tools_in_each_recipe(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / ".wade.yml").write_text(
        "version: 3\nprovider: {name: markdown, settings: {path: tasks.md}}\n"
        "ai: {default_tool: codex}\nchecks: {code: ['true']}\n"
        "recipes: {definitions: {spare: {writer: grok},\n"
        "  double: {writer: codex, alternatives: [claude, grok], test_writer: cursor,\n"
        "    docs_writer: opencode}}}\n"
    )
    test_daily.git("add", ".wade.yml")
    test_daily.git("commit", "-qm", "Set up WADE")
    window = QuotaWindow(
        name="PRIVATE",
        pool_id="PRIVATE",
        window_minutes=10080,
        used_percent=96,
        resets_at=datetime.now(UTC) + timedelta(days=2),
    )
    reading = AccountUsage(
        status=UsageStatus.AVAILABLE,
        source="PRIVATE",
        account_key="PRIVATE",
        plan="PRIVATE",
        windows=(window,),
    )
    gone = AccountUsage(status=UsageStatus.NOT_INSTALLED, source="x")
    probe = Mock(return_value=[(AIToolID.CODEX, reading), (AIToolID.CURSOR, gone)])
    monkeypatch.setattr(account_usage, "read_account_usage", probe)
    ask = Mock(return_value=reply())
    monkeypatch.setattr(api, "ask", ask)
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        for number in ("1", "2"):
            tab.post("/api/chat", json=TURN | {"id": number * 32}).raise_for_status()
        probe.assert_called_once()  # A second question soon after needs no new reading.
        prompt = ask.call_args.args[0].prompt
        facts = json.loads(prompt.splitlines()[-1])
        [codex] = facts["usage"]
        assert codex["name"] == "Codex" and codex["limits"][0]["used_percent"] == 96
        assert codex["limits"][0]["name"] == "weekly limit" and "PRIVATE" not in prompt
        recipes = facts["recipes"]["demo"]
        assert recipes["spare"]["writer"] == "grok" and recipes["feature"]["writer"] == "codex"
        double = recipes["double"]
        assert double["compares"] == ["claude", "grok"] and "compares" not in recipes["spare"]
        assert double["test_writer"] == "cursor" and double["docs_writer"] == "opencode"
        monkeypatch.setattr(account_usage, "read_account_usage", Mock(side_effect=OSError))
        ui.limits._readings = None
        assert tab.post("/api/chat", json=TURN).raise_for_status().json()["answer"]
        assert json.loads(ask.call_args.args[0].prompt.splitlines()[-1])["usage"] is None


def test_native_chat_refuses_offline_unattended_malformed_and_broader_turns() -> None:
    with CockpitServer("demo", offline=True, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        assert tab.post("/api/chat", json=TURN).status_code == 400
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = False
        assert tab.post("/api/chat", json=TURN).status_code == 400
        ui.attended = True
        for change in (
            {"repo": "other"},
            {"choice": {"tool": "cursor"}},
            {"question": " "},
            {"approved": True},
            {"page": {"name": "Tasks", "project": "other"}},
            {"page": {"name": "Task", "file": "/tmp/private"}},
        ):
            assert tab.post("/api/chat", json=TURN | change).status_code == 400


def test_lookup_does_not_follow_a_registration_changed_mid_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def respond(request: api.AskRequest, **kwargs: object) -> api.AskResult:
        assert "tracker lookup " not in request.prompt
        registry = personal.registry()
        [project] = registry.projects
        changed = project.model_copy(update={"hooks": not project.hooks})
        personal.save_registry(registry.model_copy(update={"projects": (changed,)}))
        return reply(lookup={"project": "demo", "task": "007"})

    monkeypatch.setattr(api, "ask", respond)
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        changed = tab.post("/api/chat", json=TURN)
        assert changed.status_code == 400
        assert "repositories changed" in changed.json()["message"]


def test_untrusted_or_malformed_responses_cannot_execute_or_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        api,
        "ask",
        Mock(
            side_effect=[
                reply(operation="create", secret="HIDDEN VALUE"),
                reply(draft={**DRAFT, "title": "HIDDEN VALUE\nNot a title"}),
                reply(answer=" "),
                reply().model_copy(update={"provenance": api.CliProvenance(tool=AIToolID.CODEX)}),
            ]
        ),
    )
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        turn = TURN | {"mark": repo_groups.mark(personal.registry().projects)}
        for _ in range(4):
            result = tab.post("/api/chat", json=turn)
            assert result.status_code == 400 and "HIDDEN VALUE" not in result.text


def test_stop_only_interrupts_the_active_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    waiting = threading.Event()

    def wait(request: api.AskRequest, *, cancel: threading.Event) -> api.AskResult:
        waiting.set()
        assert cancel.wait(5)
        return reply()

    monkeypatch.setattr(api, "ask", wait)
    with (
        CockpitServer("demo", offline=False, quota=None) as ui,
        browser(ui) as tab,
        ThreadPoolExecutor() as pool,
    ):
        ui.attended = True
        send = pool.submit(tab.post, "/api/chat", json=TURN, timeout=10)
        assert waiting.wait(5)
        tab.post("/api/today").raise_for_status()  # The turn cannot hold the dashboard lock.
        tab.post("/api/chat", json={"id": "2" * 32, "action": "stop"}).raise_for_status()
        assert not send.done()
        busy = tab.post("/api/chat", json=TURN | {"id": "3" * 32}).raise_for_status().json()
        assert busy == {"busy": TURN["id"]}
        tab.post("/api/chat", json={"id": busy["busy"], "action": "stop"}).raise_for_status()
        assert "Stopped" in send.result().text
        monkeypatch.setattr(api, "ask", Mock(return_value=reply()))
        tab.post("/api/chat", json=TURN).raise_for_status()


@pytest.mark.parametrize(
    "page",
    [{"project": "demo", "task": "007", "name": "Task"}, {"project": None, "name": "Tasks"}],
    ids=["one task", "tasks of every repository"],
)
def test_task_page_looks_up_the_displayed_project_task_even_with_a_personal_override(
    page: dict[str, str | None], project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / ".wade.yml").write_text("version: 3\nprovider: {name: markdown}\n")
    (project / "ISSUES.md").write_text("## #007 Delivery issue\n\nDetails of the delivery.\n")
    test_daily.git("add", ".wade.yml", "ISSUES.md")
    test_daily.git("commit", "-qm", "Add project tracker")
    ask = Mock(side_effect=[reply(lookup={"project": "demo", "task": "007"}), reply()])
    monkeypatch.setattr(api, "ask", ask)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        body = TURN | {
            "page": page | {"project_tracker": True},
            "mark": repo_groups.mark(personal.registry().projects),
        }
        tab.post("/api/chat", json=body).raise_for_status()
    prompt = ask.call_args.args[0].prompt
    assert "Details of the delivery." in prompt and "Only after timeout." not in prompt


def test_settings_of_a_replaced_checkout_stay_out(project: Path) -> None:
    (project / ".wade.yml").write_text(
        "version: 3\nprovider: {name: markdown, settings: {path: tasks.md}}\n"
        "ai: {default_tool: codex}\nrecipes: {definitions: {private-name: {writer: grok}}}\n"
    )
    test_daily.git("add", ".wade.yml")
    test_daily.git("commit", "-qm", "Set up WADE")
    [known] = personal.registry().projects
    assert "private-name" in ask_chat._recipes({"demo": known}, None)["demo"]
    moved = known.model_copy(update={"common_dir": project.parent / "elsewhere"})
    assert not ask_chat._recipes({"demo": moved}, None)


def test_usage_question_and_scoped_stats_lookup(project, monkeypatch):
    ask = Mock(
        side_effect=[reply(), reply(lookup={"project": "@stats/demo", "task": "008"}), reply()]
    )
    monkeypatch.setattr(api, "ask", ask)
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        tab.post("/api/today").raise_for_status()
        tab.post(
            "/api/chat", json=TURN | {"page": {"name": "Usage", "project": "demo"}}
        ).raise_for_status()
        tab.post("/api/chat", json=TURN).raise_for_status()
    first, _, lookup = [call.args[0].prompt for call in ask.call_args_list]
    assert '"stats": {"demo":' in first and '"unknown_direct"' in first
    assert "Local stats lookup" in lookup and '"work": []' in lookup
    assert "Confidential." not in lookup and str(project) not in lookup
