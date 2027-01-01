"""The AI sessions behind a task: which ones belong to it, and the way back into them."""

from __future__ import annotations

import json
import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from tests.integration import test_jobs
from tests.integration.delivery_project import fake_writer, git
from tests.integration.test_delivery import SUBMIT, Host
from tests.integration.test_jobs import Page, deliver, until
from wade.git.activity import locate
from wade.models.activity import Evidence
from wade.models.job import JobRequest
from wade.services import activity, job_worker, jobs, personal

host = test_jobs.host
page = test_jobs.page

# One stand-in for both launches. `claude --resume ID` says where it was opened.
TOOL = f"""if [ "${{1:-}}" = --resume ]; then
  echo "$2 $PWD" > "{{parent}}/resumed"
  exec sleep 60
fi
echo first > fix.py
{SUBMIT} > ../first
"""

SIGNER = """#!/bin/sh
cat > /dev/null
printf '\\n[GNUPG:] SIG_CREATED D 1 8 00 1 A\\n' >&2
printf -- '-----BEGIN PGP SIGNATURE-----\\n\\nx\\n-----END PGP SIGNATURE-----\\n'
"""


def claude(folder: Path, started: datetime, *, last: datetime | None = None) -> str:
    """One session as Claude Code saves it."""
    session = str(uuid4())
    place = str(folder.resolve()).replace("/", "-").replace(".", "-")
    file = Path.home() / ".claude" / "projects" / place / f"{session}.jsonl"
    file.parent.mkdir(parents=True, exist_ok=True)
    line = {"timestamp": started.isoformat(), "type": "user", "message": {"content": "A secret"}}
    file.write_text(json.dumps(line) + "\n")
    moment = (last or started).timestamp()
    os.utime(file, (moment, moment))
    return session


def codex(folder: Path, started: datetime) -> str:
    session = str(uuid4())
    file = Path.home() / ".codex" / "sessions" / "2027" / f"rollout-{session}.jsonl"
    file.parent.mkdir(parents=True, exist_ok=True)
    meta = {"id": session, "cwd": str(folder), "timestamp": started.isoformat()}
    file.write_text(json.dumps({"type": "session_meta", "payload": meta}) + "\n")
    return session


def ask(page: Page, action: str, row: dict[str, Any], **more: Any) -> Any:
    place = {"project": row["project"], "folder": row["location"]["path"]}
    body = {"action": action, **place, "branch": row["location"]["branch"], **more}
    return page.tab.post("/api/sessions", json=body)


def row_of(page: Page, folder: Path) -> dict[str, Any]:
    cards = page.tab.post("/api/today").raise_for_status().json()["cards"]
    [row] = [
        row
        for card in cards
        for row in card["work"]["local"]
        if row["location"]["path"] == str(folder)
    ]
    return dict(row)


@pytest.fixture
def delivered(host: Host, page: Page, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_writer(host.root, monkeypatch, TOOL.replace("{parent}", str(host.root.parent)))

    def approve(job_id: str) -> None:
        page.answer(job_id, page.question(job_id)["id"], approved=True)

    assert deliver(page, monkeypatch, approve).state == "done"
    return host.saved().checkout


def test_a_task_lists_every_session_in_its_own_folder(
    host: Host, page: Page, delivered: Path
) -> None:
    [writer] = [a for a in host.saved().attempts if a.stage == "writer"]
    assert writer.finished
    wrote = claude(delivered, writer.started)
    by_hand = claude(delivered, writer.finished + timedelta(minutes=5))
    other_tool = codex(delivered, writer.finished + timedelta(minutes=9))
    subagent = claude(delivered, writer.finished + timedelta(minutes=6))
    [file] = (Path.home() / ".claude" / "projects").glob(f"*/{subagent}.jsonl")
    file.rename(file.with_name("agent-a1b2c3.jsonl"))
    claude(host.root, writer.started)  # Someone else's work in the primary checkout.
    row = row_of(page, delivered)
    assert row["delivery"]["tool"] == "claude"

    reply = ask(page, "read", row).raise_for_status()
    shown = reply.json()
    assert [(s["tool"], s["id"], s["stage"]) for s in shown["found"]] == [
        ("codex", other_tool, None),
        ("claude", by_hand, None),
        ("claude", wrote, "writer"),
    ]
    assert shown["found"][0]["command"] == f"cd -- {delivered} && codex resume {other_tool}"
    assert shown["found"][2]["command"] == f"cd -- {delivered} && claude --resume {wrote}"
    assert shown["found"][2]["opens"] and not shown["found"][0]["opens"]  # No Codex here.
    assert not shown["more"] and not shown["unread"] and "secret" not in reply.text

    # An exclusion applies at once, and an unattended page never names a session.
    config = host.root / ".wade.yml"
    rules = config.read_text()
    config.write_text(rules + "\nexclude: {tasks: ['42']}\n")
    assert ask(page, "read", row).status_code == 400
    config.write_text(rules)
    page.server.attended = False
    assert ask(page, "read", row).status_code == 400


def test_a_reused_worktree_lists_only_the_sessions_of_its_branch(
    host: Host, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    folder = host.root.parent / "reused"

    def later(hours: int, *command: str) -> str:
        """Run Git that many hours ago, and open a session soon after it."""
        moment = now - timedelta(hours=hours)
        with monkeypatch.context() as patched:
            patched.setenv("GIT_COMMITTER_DATE", f"@{int(moment.timestamp())} +0000")
            git(folder if folder.exists() else host.root, *command)
        return claude(folder, moment + timedelta(minutes=30))

    claude(folder, now - timedelta(hours=11))  # An earlier worktree had the same path.
    later(9, "worktree", "add", "-q", "-b", "one", str(folder))
    first = later(7, "switch", "-q", "-c", "two")
    later(5, "switch", "-q", "one")
    second = later(3, "switch", "-q", "two")
    # Git can print signatures in its log, and a title can hold an unusual line break.
    signer = host.root.parent / "signer"
    signer.write_text(SIGNER)
    signer.chmod(0o755)
    git(folder, "config", "gpg.program", str(signer))
    git(folder, "config", "log.showSignature", "true")
    latest = later(1, "commit", "-q", "-S", "--allow-empty", "-m", "One\u2028two")
    (folder / "draft.py").write_text("x = 1\n")
    shown = ask(page, "read", row_of(page, folder)).raise_for_status().json()["found"]
    assert [session["id"] for session in shown] == [latest, second, first]


def test_the_primary_checkout_lists_only_sessions_seen_on_this_branch(
    host: Host, page: Page
) -> None:
    now = datetime.now(UTC)
    seen = claude(host.root, now - timedelta(hours=3), last=now - timedelta(hours=1))
    claude(host.root, now - timedelta(hours=9), last=now - timedelta(hours=8))
    place = locate(host.root)
    assert place
    for branch, moment in ((place.branch, 2), ("another", 8.5)):
        where = place.model_copy(update={"branch": branch})
        at = now - timedelta(hours=moment)
        activity.record(Evidence(kind="start", at=at, source="claude", location=where))
    (host.root / "draft.py").write_text("x = 1\n")
    shown = ask(page, "read", row_of(page, host.root)).raise_for_status().json()["found"]
    assert [session["id"] for session in shown] == [seen]


def test_continue_opens_the_same_session_where_it_was(
    host: Host, page: Page, delivered: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = claude(delivered, datetime.now(UTC))
    row = row_of(page, delivered)
    choice = {"tool": "claude", "session": session}
    unknown = ask(page, "continue", row, tool="claude", session=str(uuid4()))
    assert unknown.status_code == 400 and "no longer on this computer" in unknown.text
    for bad in ("--dangerous", "a b", "../x"):
        assert ask(page, "continue", row, tool="claude", session=bad).status_code == 400
    page.server.launches = False
    told = ask(page, "continue", row, **choice).raise_for_status().json()
    assert told["job"] is None and told["command"].endswith(f"claude --resume {session}")
    page.server.launches = True

    job_id = ask(page, "continue", row, **choice).raise_for_status().json()["job"]
    # A second click joins it. Another session would edit the same files at the same time.
    assert ask(page, "continue", row, **choice).json()["job"] == job_id
    later = claude(delivered, datetime.now(UTC))
    second = ask(page, "continue", row, tool="claude", session=later)
    assert second.status_code == 400 and "Continue session" in second.text
    # Tasks from one plan share its folder, and each can have a delivery of its own.
    common = personal.by_alias("client").common_dir
    asked = jobs.load(common, job_id).request
    assert isinstance(asked, JobRequest) and asked.session
    session_there = asked.session.model_copy(update={"id": later})
    sibling = asked.model_copy(update={"run_id": uuid4().hex, "session": session_there})
    with pytest.raises(jobs.JobError, match="Continue session"):
        jobs.launch(sibling, label="Continue session", subject="Another task")

    resumed = host.root.parent / "resumed"
    seen: list[dict[str, Any]] = []

    def visit() -> None:
        until(resumed.exists)
        seen.append(page.job(job_id))
        page.command(job_id, "finish")

    tab = threading.Thread(target=visit)
    tab.start()
    job_worker.main(str(common), job_id)
    tab.join()
    assert resumed.read_text().split() == [session, str(delivered)]
    assert seen[0]["tool"] == "claude" and seen[0]["label"] == "Continue session"
    assert seen[0]["can_finish"]
    job = jobs.load(common, job_id)
    assert job.state == "done" and job.message.startswith("Session closed.")
    assert job.branch == "wade/42"  # So a new exclusion would have hidden it.


def test_a_session_waits_while_wade_works_in_its_folder(
    host: Host, page: Page, delivered: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = claude(delivered, datetime.now(UTC))
    row = row_of(page, delivered)
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
    job_id = ask(page, "continue", row, tool="claude", session=session).json()["job"]
    run = host.saved()
    monkeypatch.setattr("wade.services.delivery.records.busy", lambda saved: saved.id == run.id)
    common = personal.by_alias("client").common_dir
    job_worker.main(str(common), job_id)
    job = jobs.load(common, job_id)
    assert job.state == "failed" and "WADE is working in this folder" in job.message
    assert not (host.root.parent / "resumed").exists()
