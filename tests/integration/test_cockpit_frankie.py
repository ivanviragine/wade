"""Ask Frankie from the page. The conversation itself is covered by test_frankie.py."""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID

from tests.integration import test_cockpit_settings, test_daily
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_cockpit_settings import Answer
from tests.integration.test_daily import cli
from wade.models.job import JobTerminal
from wade.services import (
    frankie,
    frankie_session,
    job_views,
    job_worker,
    jobs,
    personal,
    registration,
)
from wade.services.cockpit_server import CockpitServer
from wade.services.delivery import terminal

project = test_daily.project
finish = test_cockpit_settings.finish
CHOICE = {"tool": "codex", "model": "gpt-6.2-sol", "effort": "high"}
ASK = {"action": "ask", "choice": CHOICE}


@pytest.fixture(autouse=True)
def tools(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cli("repo", "add", "--as", "demo")
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))


def test_ask_from_the_page_after_seeing_what_opens(
    finish: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    talk = Mock(return_value=0)
    monkeypatch.setattr(terminal, "converse", talk)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:

        def ask(**values: Any) -> dict[str, Any]:
            reply = tab.post("/api/frankie", json=ASK | values)
            assert reply.status_code in (200, 400), reply.text
            body: dict[str, Any] = reply.json()
            return body

        shown = tab.post("/api/frankie", json={"action": "read"}).raise_for_status().json()
        assert not shown["repo"] and "high" in shown["settings"]["tools"]["codex"]["efforts"]
        for extra in ({"approved": True}, {"path": "/tmp"}, {"choice": {"tool": "sh"}}):
            assert "Check" in ask(**extra)["message"]
        assert "Unknown" in ask(repo="other")["message"]
        assert "Install" in ask(choice={"tool": "claude"})["message"]

        # Without a terminal of its own, the page hands over the same launch.
        question = "What's blocking the release?"
        command = shlex.split(ask(repo="demo", question=question)["command"])
        assert command[-4:] == ["--repo", "demo", "--", question] and "gpt-6.2-sol" in command
        assert not jobs.history([Path.home()])

        ui.hosts = ui.launches = True
        declined = finish(ask(question=question), False)
        assert declined["state"] == "stopped" and not talk.called
        pending = ask(repo="demo", question=question)
        done = finish(pending, True)
        assert "codex" in done["question"] and done["state"] == "done"
        assert question in done["facts"] and "Reads\ndemo" in done["facts"]
        assert "own permissions" in done["facts"]
        assert "Task creation" in done["facts"] and "ask for your approval" in done["facts"]
        [((words, place), _)] = talk.call_args_list
        assert words[-2:] == ["wade.services.frankie_session", pending["job"]]
        assert place == Path.home() and question not in words
        talk.return_value = 9
        failed = finish(ask(), True)
        assert failed["state"] == "failed" and "code 9" in failed["message"]
        assert frankie.OPENING in failed["facts"] and "All registered" in failed["facts"]


def test_a_conversation_is_listed_where_it_belongs(finish: Answer) -> None:
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.hosts = ui.launches = True
        assert tab.post("/api/frankie", json={"action": "read"}).json()["repo"] == "demo"
        refused = tab.post("/api/frankie", json=ASK | {"repo": "another"})
        assert refused.status_code == 400
        scoped = tab.post("/api/frankie", json=ASK).json()["job"]
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.hosts = ui.launches = True
        wide = tab.post("/api/frankie", json=ASK).json()["job"]
        # A double click joins the first request, until its conversation opens.
        assert tab.post("/api/frankie", json=ASK).json()["job"] == wide
        job = jobs.load(Path.home(), wide)
        opened = JobTerminal(pid=os.getpid(), cwd=Path.home(), can_finish=True)
        jobs.save(job.model_copy(update={"terminal": opened}))
        assert tab.post("/api/frankie", json=ASK).json()["job"] != wide
        assert tab.post("/api/frankie", json=ASK | {"question": "Why?"}).json()["job"] != wide
    assert [job.id for job in job_views.recent("demo").jobs] == [scoped]
    listed = {job.id: job.project for job in job_views.recent(None).jobs}
    assert listed[scoped] == "demo" and listed[wide] == "All repositories" and len(listed) == 4
    with pytest.raises(jobs.JobError):
        job_views.find("demo", wide)
    with pytest.raises(SystemExit, match="wade frankie"):
        frankie_session.main(wide)


def test_an_approval_names_one_exact_repository(
    finish: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    talk = Mock(return_value=0)
    monkeypatch.setattr(terminal, "converse", talk)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.hosts = ui.launches = True
        waiting = tab.post("/api/frankie", json=ASK | {"repo": "demo"}).json()
        # Another repository must not take the alias while a question about this one is open.
        with pytest.raises(personal.PersonalError, match="still running"):
            registration.remove("demo")
        cli("repo", "add", "--as", "demo", "--exclude-task", "42")
        job_worker.main(str(Path.home()), waiting["job"])
        ended = jobs.load(Path.home(), waiting["job"])
        assert ended.state == "failed" and not ended.facts and not talk.called
        registration.remove("demo")


def test_save_the_assistant_also_offline(finish: Answer) -> None:
    save = {"action": "save", "choice": CHOICE}
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        assert "config frankie" in tab.post("/api/frankie", json=save).json()["command"]
        ui.hosts = True
        assert "online" in tab.post("/api/frankie", json=ASK).json()["message"]
        assert finish(tab.post("/api/frankie", json=save).json(), False)["state"] == "stopped"
        assert not frankie.settings().default
        saved = finish(tab.post("/api/frankie", json=save).json(), True)
        assert "Saved" in saved["message"] and "gpt-6.2-sol" in saved["facts"]
        [record] = [job for job in jobs.history([Path.home()]) if job.state == "done"]
        earlier = record.request.model_copy(update={"kind": "oracle"})  # Before the rename.
        jobs.save(record.model_copy(update={"request": earlier}))
        assert record.id in {job.id for job in job_views.recent(None).jobs}
        jobs.save(record.model_copy(update={"owner": os.getppid()}))
        with pytest.raises(SystemExit, match="wade frankie"):
            frankie_session.main(record.id)  # Saving a default never opens an assistant.
    default = frankie.settings().default
    assert default and default.model_dump() == CHOICE
