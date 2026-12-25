"""Connect a calendar from the page. Google is a stand-in, its return to WADE is real."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest

from tests.integration import test_cockpit_settings, test_daily
from tests.integration.test_calendar import BUSY, CLIENT, SCOPE, TOKEN, reply
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_cockpit_settings import Answer
from tests.integration.test_daily import cli
from wade.models.availability import CalendarGrant
from wade.services import availability, job_views, jobs, personal, registration
from wade.services.cockpit_server import CockpitServer
from wade.utils import safe_state

project = test_daily.project
finish = test_cockpit_settings.finish
FILE = json.dumps({"installed": CLIENT})


def google(url: str, **options: Any) -> httpx.Response:
    if url == TOKEN:
        tokens = {"refresh_token": "TEST_REFRESH", "access_token": "TEST_ACCESS", "scope": SCOPE}
        return reply(url, tokens)
    assert url == BUSY
    asked = options["json"]
    period = {name: asked[name] for name in ("timeMin", "timeMax")}
    return reply(url, {**period, "calendars": {"primary": {"busy": []}}})


def approve(url: str, *, granted: bool = True) -> None:
    """What Google's page does after the developer decides."""
    query = parse_qs(urlsplit(url).query)
    assert query["scope"] == [SCOPE] and "client_secret" not in query
    back = urlsplit(query["redirect_uri"][0])
    outcome = {"code": "private_code"} if granted else {"error": "access_denied"}
    params = urlencode({"state": query["state"][0], **outcome})
    with socket.create_connection((back.hostname, back.port), timeout=4) as conn:
        conn.sendall(f"GET {back.path}?{params} HTTP/1.0\r\n\r\n".encode())
        assert b"200" in conn.recv(1024)


def save(monkeypatch: pytest.MonkeyPatch) -> Path:
    grant = CalendarGrant(client_id="saved", client_secret="TEST_SECRET", refresh_token="OLD")
    assert safe_state.atomic_write_state_file(
        Path.home(), personal.PERSONAL, availability.CALENDAR, grant.model_dump_json().encode()
    )
    monkeypatch.setattr(httpx, "post", google)
    return Path.home() / ".wade/personal/calendar.json"


@pytest.fixture
def decide(monkeypatch: pytest.MonkeyPatch) -> Callable[[bool], list[str]]:
    """Approve or refuse in the account as soon as the action shows its link."""

    shown = jobs.sign_in

    def when_shown(granted: bool) -> list[str]:
        links: list[str] = []

        def sign_in(url: str) -> None:
            shown(url)
            links.append(url)
            threading.Thread(target=approve, args=(url,), kwargs={"granted": granted}).start()

        monkeypatch.setattr(jobs, "sign_in", sign_in)
        return links

    return when_shown


def test_connect_reconnect_and_disconnect(
    project: Path, finish: Answer, decide: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "demo")
    monkeypatch.setattr(httpx, "post", google)
    state = Path.home() / ".wade/personal/calendar.json"
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui) as tab:

        def send(code: int = 200, **values: Any) -> dict[str, Any]:
            answer = tab.post("/api/calendar", json=values)
            assert answer.status_code == code, answer.text
            return answer.json()

        assert send(action="read") == {"saved": False, "problem": ""}
        for wrong in ("{}", "not json", "[]", json.dumps({"installed": {"client_id": "x"}})):
            assert "Desktop app JSON" in send(400, action="connect", file=wrong)["message"]
        web = json.dumps({"web": CLIENT})
        assert "belongs to a web app" in send(400, action="connect", file=web)["message"]
        assert "No calendar" in send(400, action="reconnect")["message"]
        assert "No calendar" in send(400, action="disconnect")["message"]
        assert "Choose" in send(400, action="connect", file=FILE, path="/tmp")["message"]

        # Without a terminal of its own, the page hands over the command.
        shown = send(action="connect", file=FILE)
        assert shown["command"].endswith("calendar connect --credentials FILE")
        assert not jobs.history([Path.home()])

        ui.hosts = ui.launches = True
        declined = finish(send(action="connect", file=FILE), False)
        assert declined["state"] == "stopped" and "No calendar connected" in declined["message"]
        assert "No titles" in declined["facts"] and CLIENT["client_id"] in declined["facts"]

        links = decide(granted=False)
        refused = finish(send(action="connect", file=FILE), True)
        assert refused["state"] == "failed" and "not granted" in refused["message"]
        assert len(links) == 1 and not state.exists()

        pending = send(action="connect", file=FILE)
        assert send(action="connect", file=FILE)["job"] == pending["job"]
        registration.remove("demo")  # A sign-in belongs to no repository and holds none back.
        other = json.dumps({"installed": {**CLIENT, "client_id": "another"}})
        assert "Finish it first" in send(400, action="connect", file=other)["message"]
        decide(granted=True)
        done = finish(pending, True)
        assert done["state"] == "done" and "TEST_REFRESH" in state.read_text()
        view = tab.post("/api/today").raise_for_status().json()
        assert view["availability"]["state"] == "current"
        assert send(action="read")["saved"]

        # Google can end the permission. The client on this computer still works.
        state.write_text(state.read_text().replace("TEST_REFRESH", "ENDED"))
        assert finish(send(action="reconnect"), True)["state"] == "done"
        assert "TEST_REFRESH" in state.read_text()

        kept = finish(send(action="disconnect"), False)
        assert kept["state"] == "stopped" and state.exists()
        assert "Disconnected" in finish(send(action="disconnect"), True)["message"]
        assert not state.exists()

    # No secret stays with the actions, whatever became of each one.
    records = Path.home() / ".wade/delivery"
    text = "".join(f.read_text() for f in records.rglob("*") if f.is_file())
    assert CLIENT["client_id"] in text
    for private in ("TEST_SECRET", "TEST_REFRESH", "TEST_ACCESS", "private_code", "accounts."):
        assert private not in text


def test_a_stop_leaves_no_copy_of_the_client(
    project: Path, finish: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = Path.home() / ".wade/delivery"
    shown = jobs.sign_in

    def stop(url: str) -> None:
        shown(url)
        job = jobs.current()
        assert job and job_views.find(None, job.id).sign_in == url
        assert job_views.recent(None).jobs[0].state == "waiting"
        jobs.request(job, "stop")

    def left() -> list[Path]:
        return [f for f in kept.rglob("*") if f.is_file() and "TEST_SECRET" in f.read_text()]

    monkeypatch.setattr(jobs, "sign_in", stop)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.hosts = ui.launches = True
        request = {"action": "connect", "file": FILE}
        early = job_views.find(None, tab.post("/api/calendar", json=request).json()["job"])
        assert len(left()) == 1
        jobs.request(early, "stop")
        with pytest.raises(jobs.Stopped), jobs.owned(early.common, early.id):
            time.sleep(10)
        assert not left()

        ended = finish(tab.post("/api/calendar", json=request).json(), True)
        assert ended["state"] == "stopped" and not left()
        assert not any(job.sign_in for job in jobs.history([Path.home()]))


def test_an_offline_page_can_only_disconnect(
    project: Path, finish: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = save(monkeypatch)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        ui.hosts = True
        for request in ({"action": "connect", "file": FILE}, {"action": "reconnect"}):
            answer = tab.post("/api/calendar", json=request)
            assert answer.status_code == 400 and "online" in answer.json()["message"]
        pending = tab.post("/api/calendar", json={"action": "disconnect"}).json()
        assert finish(pending, True)["state"] == "done" and not state.exists()


def test_an_unreadable_connection_can_be_replaced(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(monkeypatch).write_text("{")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        shown = tab.post("/api/calendar", json={"action": "read"}).json()
        assert not shown["saved"] and "Connect it again" in shown["problem"]
