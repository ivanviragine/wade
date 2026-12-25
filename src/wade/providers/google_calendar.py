"""Google desktop authorization and primary calendar free/busy. No event API."""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from wade.models.availability import CalendarGrant, DesktopClient, Interval

_SCOPE = "https://www.googleapis.com/auth/calendar.freebusy"
_TOKEN = "https://oauth2.googleapis.com/token"
_FREE_BUSY = "https://www.googleapis.com/calendar/v3/freeBusy"


class CalendarError(ValueError):
    """Display only a bounded message. Never echo an authorization response."""


def _authorize(
    client: DesktopClient, present: Callable[[str | None], None]
) -> tuple[str, str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    state = secrets.token_urlsafe(32)
    code: str | None = None

    class Callback(BaseHTTPRequestHandler):
        timeout = 4

        def log_message(self, format: str, *args: object) -> None:
            pass  # A callback URL contains a single-use authorization code.

        def do_GET(self) -> None:
            nonlocal code
            url = urlsplit(self.path)
            fields = parse_qs(url.query)
            if url.path != "/callback" or fields.get("state") != [state]:
                self.send_error(400)
                return
            values = fields.get("code", [])
            code = values[0] if len(values) == 1 and "error" not in fields else ""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"Return to WADE to finish.")

    with HTTPServer(("127.0.0.1", 0), Callback) as listener:
        redirect = f"http://127.0.0.1:{listener.server_port}/callback"
        query = urlencode(
            {
                "client_id": client.client_id,
                "response_type": "code",
                "redirect_uri": redirect,
                "scope": _SCOPE,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "access_type": "offline",
                "prompt": "consent",
            }
        )
        present(f"https://accounts.google.com/o/oauth2/v2/auth?{query}")
        deadline = time.monotonic() + 180
        while code is None:
            listener.timeout = deadline - time.monotonic()
            if listener.timeout <= 0:
                raise CalendarError("Google Calendar authorization timed out.")
            listener.handle_request()
    present(None)  # The link works once.
    if not code:
        raise CalendarError("Google Calendar permission was not granted.")
    return code, verifier, redirect


def _exchange(client: DesktopClient, **fields: str) -> dict[str, str]:
    response = httpx.post(
        _TOKEN,
        data={
            "client_id": client.client_id,
            "client_secret": client.client_secret,
            **fields,
        },
        timeout=8,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("scope", _SCOPE) != _SCOPE:
        raise CalendarError("Expected Google free/busy permission only.")
    return payload


def connect(client: DesktopClient, present: Callable[[str | None], None]) -> CalendarGrant:
    try:
        code, verifier, redirect = _authorize(client, present)
        token = _exchange(
            client,
            grant_type="authorization_code",
            code=code,
            code_verifier=verifier,
            redirect_uri=redirect,
        )
        return CalendarGrant(
            client_id=client.client_id,
            client_secret=client.client_secret,
            refresh_token=token["refresh_token"],
        )
    except CalendarError:
        raise
    except (httpx.HTTPError, KeyError, ValueError, OSError):
        raise CalendarError(
            "Could not connect Google Calendar. Check the desktop app and retry."
        ) from None


def busy(grant: CalendarGrant, period: Interval) -> tuple[Interval, ...]:
    """Read one bounded period. Missing evidence must never become a free day."""
    try:
        token = _exchange(grant, grant_type="refresh_token", refresh_token=grant.refresh_token)[
            "access_token"
        ]
        if not token:
            raise ValueError
        response = httpx.post(
            _FREE_BUSY,
            headers={"Authorization": f"Bearer {token}"},
            json={
                "timeMin": period.start.isoformat(),
                "timeMax": period.end.isoformat(),
                "items": [{"id": "primary"}],
            },
            timeout=8,
        )
        response.raise_for_status()
        data = response.json()
        span = Interval(start=data["timeMin"], end=data["timeMax"])
        primary = data["calendars"]["primary"]
        if (
            span.start > period.start
            or span.end < period.end
            or not isinstance(primary, dict)
            or primary.get("errors")
            or not isinstance(primary.get("busy"), list)
        ):
            raise ValueError
        return tuple(Interval.model_validate(slot) for slot in primary["busy"])
    except (httpx.HTTPError, KeyError, ValueError, OSError, TypeError):
        raise CalendarError(
            "Google Calendar availability is incomplete. Check the connection."
        ) from None
