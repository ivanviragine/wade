"""Ask WADE from the page. The conversation itself is covered by test_ask.py."""

from __future__ import annotations

import json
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
from tests.integration.test_daily import cli, git
from wade.models.cockpit_ask import AskOperation
from wade.models.cockpit_calendar import CalendarOperation
from wade.models.cockpit_launch import Ready
from wade.models.job import Job, JobTerminal
from wade.services import (
    approval,
    ask,
    ask_session,
    cockpit_ask,
    daily,
    job_views,
    job_worker,
    jobs,
    personal,
    registration,
    repo_groups,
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

        def send(**values: Any) -> dict[str, Any]:
            mark = repo_groups.mark(personal.registry().projects)
            reply = tab.post("/api/ask", json=ASK | {"mark": mark} | values)
            assert reply.status_code in (200, 400), reply.text
            body: dict[str, Any] = reply.json()
            return body

        shown = tab.post("/api/ask", json={"action": "read"}).raise_for_status().json()
        assert not shown["repo"] and "high" in shown["settings"]["tools"]["codex"]["efforts"]
        for extra in ({"approved": True}, {"path": "/tmp"}, {"choice": {"tool": "sh"}}):
            assert "Check" in send(**extra)["message"]
        assert "Unknown" in send(repo="other")["message"]
        assert "Install" in send(choice={"tool": "claude"})["message"]

        ui.hosts = ui.launches = False
        # Without a terminal of its own, the page hands over the same launch.
        question = "What's blocking the release?"
        binding = {"repo": "demo", "mark": repo_groups.mark([personal.by_alias("demo")])}
        assert "Refresh" in send(repo="demo", mark=None, question=question)["message"]
        command = shlex.split(send(**binding, question=question)["command"])
        assert command[-4:] == ["--repo", f"demo@repo.{binding['mark']}", "--", question]
        assert "gpt-6.2-sol" in command
        assert not jobs.history([Path.home()])

        ui.hosts = ui.launches = True
        details = send(**binding, action="context")["pointers"]
        assert details["Folder"] == str(personal.by_alias("demo").root)
        pending = send(**binding, question=question, context={"Page": "Task", "Task": "42"})
        tab.post(
            "/api/ask", json={"action": "page", "job": pending["job"], "context": {"Page": "Plan"}}
        ).raise_for_status()
        monkeypatch.setenv(ask.PAGE_ENV, pending["job"])
        assert json.loads(cli("ask", "--page")) == {"Page": "Plan"}
        job_worker.main(str(Path.home()), pending["job"])
        done = jobs.load(Path.home(), pending["job"])
        assert done.state == "done" and not done.question
        [((words, place), _)] = talk.call_args_list
        assert words[-2:] == ["wade.services.ask_session", pending["job"]]
        assert place == personal.by_alias("demo").root and question not in words
        talk.return_value = 9
        failed = send()["job"]
        job_worker.main(str(Path.home()), failed)
        ended = jobs.load(Path.home(), failed)
        assert ended.state == "failed" and "code 9" in ended.message


def test_a_wide_question_keeps_the_approved_registry(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mark = repo_groups.mark(personal.registry().projects)
    talk = Mock(return_value=0)
    monkeypatch.setattr(terminal, "converse", talk)
    monkeypatch.setattr(jobs, "show", Mock())
    added = project.parent / "added"
    git("clone", "-q", str(project), str(added))

    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.hosts = ui.launches = False
        request = ASK | {"mark": mark, "question": "What should I do next?"}
        shown = tab.post("/api/ask", json=request).raise_for_status().json()
        assert shlex.split(shown["command"])[-4:-2] == ["--registered", mark]
        response = cockpit_ask.respond(None, json.dumps(request).encode(), offline=False)
        assert isinstance(response, Ready) and isinstance(response.request, AskOperation)
        cli("repo", "add", str(added), "--as", "added")
        with pytest.raises(personal.PersonalError, match="repositories changed"):
            cockpit_ask.perform(response.request)
        assert tab.post("/api/ask", json=request).status_code == 400
        assert "repositories changed" in cli("ask", "--json", "--registered", mark, ok=False)
        collect = Mock(side_effect=AssertionError("A stale question must never read a checkout"))
        monkeypatch.setattr(daily, "_local", collect)
        with pytest.raises(personal.PersonalError, match="repositories changed"):
            ask.briefing(None, offline=True, registered=mark)
        collect.assert_not_called()
        talk.assert_not_called()


@pytest.mark.parametrize("explicit", [False, True])
def test_an_approved_terminal_chat_keeps_its_registry_for_follow_up_reads(
    project: Path, monkeypatch: pytest.MonkeyPatch, explicit: bool
) -> None:
    original = personal.registry()
    [demo] = original.projects
    mark = repo_groups.mark(original.projects)
    added = project.parent / "added"
    git("clone", "-q", str(project), str(added))
    newcomer = demo.model_copy(
        update={"alias": "added", "root": added, "common_dir": added / ".git"}
    )
    home = Path.home()
    jobs.save(
        Job(
            project="",
            common=home,
            label="Calendar",
            subject="Calendar sign-in",
            request=CalendarOperation(root=home, common_dir=home, action="reconnect"),
        )
    )

    def launch(**options: Any) -> list[str]:
        assert os.environ[personal.ASK_REGISTRY_ENV] == mark
        assert f"{personal.ASK_REGISTRY_ENV}={mark} wade" in options["instructions"]
        cli("today", "--offline")
        personal.save_registry(
            original.model_copy(update={"projects": (*original.projects, newcomer)})
        )
        assert "repositories changed" in cli("today", "--offline", ok=False)
        assert "repositories changed" in cli("jobs", ok=False)
        return ["codex"]

    monkeypatch.setattr(
        ask,
        "adapter_for",
        lambda _: Mock(build_launch_command=launch, build_launch_environment=lambda: {}),
    )
    monkeypatch.setattr(ask, "run_with_transcript", lambda *args, **kwargs: 0)
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    args = ["--registered", mark] if explicit else ["--all"]
    cli("ask", "--tool", "codex", *args, "What next?")
    assert personal.ASK_REGISTRY_ENV not in os.environ
    assert personal.by_alias("added") == newcomer


def test_a_terminal_question_preserves_a_fixed_project_reference() -> None:
    cli("project", "create", "Demo", "demo")
    target = "demo@" + repo_groups.bound("Demo")
    ready = cockpit_ask.respond(target, json.dumps(ASK).encode(), offline=False)
    assert isinstance(ready, Ready) and isinstance(ready.request, AskOperation)
    assert shlex.split(ready.command)[-2:] == ["--repo", target]
    cli("project", "remove", "Demo", "demo")
    home = Path.home()
    jobs.save(
        Job(
            project="",
            common=home,
            label="Calendar",
            subject="Calendar sign-in",
            request=CalendarOperation(root=home, common_dir=home, action="reconnect"),
        )
    )
    assert "project have changed" in cli("jobs", "--repo", target, ok=False)
    with pytest.raises(personal.PersonalError, match="project have changed"):
        cockpit_ask.verify(ready.request)


def test_a_conversation_is_listed_where_it_belongs(finish: Answer) -> None:
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.hosts = ui.launches = True
        assert tab.post("/api/ask", json={"action": "read"}).json()["repo"] == "demo"
        refused = tab.post("/api/ask", json=ASK | {"repo": "another"})
        assert refused.status_code == 400
        scoped = tab.post("/api/ask", json=ASK).json()["job"]
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.hosts = ui.launches = True
        bound = ASK | {"mark": repo_groups.mark(personal.registry().projects)}
        wide = tab.post("/api/ask", json=bound).json()["job"]
        # A double click joins the first request, until its conversation opens.
        assert tab.post("/api/ask", json=bound).json()["job"] == wide
        job = jobs.load(Path.home(), wide)
        opened = JobTerminal(pid=os.getpid(), cwd=Path.home(), can_finish=True)
        jobs.save(job.model_copy(update={"terminal": opened}))
        assert tab.post("/api/ask", json=bound).json()["job"] != wide
        assert tab.post("/api/ask", json=bound | {"question": "Why?"}).json()["job"] != wide
    assert [job.id for job in job_views.recent("demo").jobs] == [scoped]
    listed = {job.id: job.project for job in job_views.recent(None).jobs}
    assert listed[scoped] == "demo" and listed[wide] == "All repositories" and len(listed) == 4
    with pytest.raises(jobs.JobError):
        job_views.find("demo", wide)
    with pytest.raises(SystemExit, match="wade ask"):
        ask_session.main(wide)


def test_an_approval_names_one_exact_repository(
    finish: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    talk = Mock(return_value=0)
    monkeypatch.setattr(terminal, "converse", talk)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.hosts = ui.launches = True
        reply = tab.post(
            "/api/ask",
            json=ASK | {"repo": "demo", "mark": repo_groups.mark([personal.by_alias("demo")])},
        ).raise_for_status()
        waiting = reply.json()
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
        ui.hosts = False
        assert "config ask" in tab.post("/api/ask", json=save).json()["command"]
        ui.hosts = True
        assert "online" in tab.post("/api/ask", json=ASK).json()["message"]
        assert finish(tab.post("/api/ask", json=save).json(), False)["state"] == "stopped"
        assert not ask.settings().default
        saved = finish(tab.post("/api/ask", json=save).json(), True)
        assert "Saved" in saved["message"] and "gpt-6.2-sol" in saved["facts"]
        [record] = [job for job in jobs.history([Path.home()]) if job.state == "done"]
        earlier = record.request.model_copy(update={"kind": "oracle"})  # Before the rename.
        jobs.save(record.model_copy(update={"request": earlier}))
        assert record.id in {job.id for job in job_views.recent(None).jobs}
        jobs.save(record.model_copy(update={"owner": os.getppid()}))
        with pytest.raises(SystemExit, match="wade ask"):
            ask_session.main(record.id)  # Saving a default never opens an assistant.
    default = ask.settings().default
    assert default and default.model_dump() == CHOICE
