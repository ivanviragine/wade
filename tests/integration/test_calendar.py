"""Real loopback browser return, disposable profile, no live credentials or Google traffic."""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import stat
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
import typer

from tests.integration import test_daily
from tests.integration.test_daily import cli, result
from wade.models.availability import CalendarGrant, Interval
from wade.providers import google_calendar
from wade.services import approval, availability

project = test_daily.project
CLIENT = {
    "client_id": "example.apps.googleusercontent.com",
    "client_secret": "TEST_SECRET",
    "token_uri": "https://untrusted.invalid/other",
}
GRANT = CalendarGrant(client_id="client", client_secret="TEST_SECRET", refresh_token="TEST_REFRESH")
SCOPE = "https://www.googleapis.com/auth/calendar.freebusy"
TOKEN = "https://oauth2.googleapis.com/token"
BUSY = "https://www.googleapis.com/calendar/v3/freeBusy"


def reply(url: str, data: object, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=data, request=httpx.Request("POST", url))


def test_local_permission_then_free_busy_only_and_disconnect(
    project: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "desktop with spaces.json"
    file.write_text(json.dumps({"installed": CLIENT}))
    state = Path.home() / ".wade/personal/calendar.json"
    cli("repo", "add", "--as", "local")
    connect = ("calendar", "connect", "--credentials", str(file))
    assert "separate terminal" in cli(*connect, ok=False)
    assert not state.exists()
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    echo = typer.echo
    query: dict[str, list[str]] = {}
    requests = []
    sockets = []

    def browser(message: str, **kwargs: Any) -> None:
        echo(message, **kwargs)
        if not message.startswith("https://accounts.google.com/"):
            return
        query.update(parse_qs(urlsplit(message).query))
        assert query["scope"] == [SCOPE] and query["code_challenge_method"] == ["S256"]
        assert "client_secret" not in query
        redirect = urlsplit(query["redirect_uri"][0])
        assert redirect.hostname == "127.0.0.1" and redirect.port
        for state_id, code in (("unrelated", "private_wrong"), (query["state"][0], "private_code")):
            conn = pool.enter_context(
                socket.create_connection((redirect.hostname, redirect.port), timeout=4)
            )
            params = urlencode({"state": state_id, "code": code})
            conn.sendall(f"GET {redirect.path}?{params} HTTP/1.0\r\n\r\n".encode())
            sockets.append(conn)

    def server(url: str, **kwargs: Any) -> httpx.Response:
        requests.append(url)
        if url == TOKEN:
            data = kwargs["data"]
            if data["grant_type"] == "authorization_code":
                assert data["code"] == "private_code"
                digest = hashlib.sha256(data["code_verifier"].encode()).digest()
                assert query["code_challenge"] == [
                    base64.urlsafe_b64encode(digest).decode().rstrip("=")
                ]
                assert data["redirect_uri"] == query["redirect_uri"][0]
                return reply(
                    url,
                    {
                        "refresh_token": "TEST_REFRESH",
                        "access_token": "TEST_ACCESS",
                        "scope": SCOPE,
                    },
                )
            assert data["grant_type"] == "refresh_token" and data["refresh_token"] == "TEST_REFRESH"
            return reply(url, {"access_token": "TEST_ACCESS"})
        assert url == BUSY and kwargs["headers"] == {"Authorization": "Bearer TEST_ACCESS"}
        request = kwargs["json"]
        assert request["items"] == [{"id": "primary"}]
        assert set(request) == {"items", "timeMin", "timeMax"}
        begin = datetime.fromisoformat(request["timeMin"])

        def when(minutes: int, seconds: int = 0) -> str:
            return (begin + timedelta(minutes=minutes, seconds=seconds)).astimezone(UTC).isoformat()

        return reply(
            url,
            {
                "timeMin": request["timeMin"],
                "timeMax": request["timeMax"],
                "calendars": {
                    "primary": {
                        "busy": [
                            {"start": when(40), "end": when(60, 1), "title": "TEST_TITLE"},
                            {"start": when(30, 57), "end": when(50)},
                        ]
                    }
                },
            },
        )

    monkeypatch.setattr(httpx, "post", server)
    with ExitStack() as pool, monkeypatch.context() as browser_patch:
        browser_patch.setattr(typer, "echo", browser)
        text = cli(*connect)
        assert b"400" in sockets[0].recv(1024)
        assert b"200" in sockets[1].recv(1024)
    assert "connected" in text and "connection saved" in cli("calendar", "status")
    assert stat.S_IMODE(state.stat().st_mode) == 0o600
    assert "TEST_REFRESH" in state.read_text() and "TEST_ACCESS" not in state.read_text()
    cmd = ("day-plan", "--date", "2035-01-01", "--hours", "09:00-11:00")
    plan = result(*cmd)
    assert plan["available_minutes"] == 89
    assert len(plan["availability"]["blocks"]) == 2
    assert requests == [TOKEN, TOKEN, BUSY]
    assert result(*cmd, "--offline")["available_minutes"] is None
    assert requests == [TOKEN, TOKEN, BUSY]
    assert all(word not in text + str(plan) for word in ("TEST_", "private_code", "private_wrong"))
    assert "TEST_TITLE" not in test_daily.files()
    monkeypatch.setattr(approval, "confirm_action", lambda *_: False)
    cli("calendar", "disconnect")
    assert state.exists()
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    assert "Disconnected" in cli("calendar", "disconnect")
    assert not state.exists() and requests == [TOKEN, TOKEN, BUSY]


@pytest.mark.parametrize(
    "failure", ["partial", "missing", "reversed", "unknown", "scope", "http", "invalid"]
)
def test_bad_google_read_is_never_a_free_day_or_a_raw_diagnostic(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    monkeypatch.setattr(availability, "_grant", lambda: GRANT)

    def post(url: str, **parameters: Any) -> httpx.Response:
        if url == TOKEN:
            if failure == "scope":
                return reply(
                    url, {"scope": SCOPE + " private_calendar", "access_token": "private_auth"}
                )
            if failure == "http":
                return reply(url, {"message": "private_provider"}, 401)
            return reply(url, {"access_token": "private_access"})
        request = parameters["json"]
        lower, upper = request["timeMin"], request["timeMax"]
        data: dict[str, object] = {"busy": []}
        if failure == "invalid":
            data["busy"] = [{"title": "private_meeting"}]
        if failure == "partial":
            data["errors"] = [{"reason": "private_error"}]
        if failure == "missing":
            del data["busy"]
        if failure == "reversed":
            data["busy"] = [{"start": upper, "end": lower}]
        return reply(
            url,
            {
                "timeMin": lower,
                "timeMax": upper,
                "calendars": {"other" if failure == "unknown" else "primary": data},
            },
        )

    monkeypatch.setattr(httpx, "post", post)
    report = availability.read(date(2035, 1, 1))
    assert report.state == "unavailable" and report.blocks == ()
    assert "private" not in report.model_dump_json()


def test_elapsed_time_and_busy_boundaries_do_not_reappear(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(availability, "_grant", lambda: GRANT)
    now = datetime(2035, 1, 1, 10, 25, 51).astimezone()
    busy = Mock(
        return_value=(
            Interval(start=now - timedelta(hours=4), end=now - timedelta(hours=1)),
            Interval(start=now + timedelta(hours=1), end=now + timedelta(hours=4)),
        )
    )
    monkeypatch.setattr(google_calendar, "busy", busy)
    report = availability.read(now.date(), hours="09:00-12:00", now=now)
    assert [b.minutes for b in report.blocks] == [59]
    assert report.blocks[0].start.minute == 26
    assert availability.read(now.date(), hours="08:00-09:00", now=now).blocks == ()
    assert busy.call_count == 1
