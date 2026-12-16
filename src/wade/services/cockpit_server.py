"""A short-lived loopback origin for a single developer, with no request logging."""

from __future__ import annotations

import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

from wade.models.cockpit import Overview, ReportRequest
from wade.services import cockpit, registration
from wade.utils.templates import get_templates_dir

_ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.css": ("app.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}


class CockpitServer(ThreadingHTTPServer):
    """Use a random port and secret for each invocation. Never accept a bind address."""

    def __init__(self, repo: str | None, *, offline: bool, quota: str | None) -> None:
        self.repo = repo
        self.offline = offline
        self.quota = quota
        self.token = secrets.token_urlsafe(32)
        self.view: Overview | None = None
        self.lock = threading.Lock()
        folder = get_templates_dir() / "cockpit"
        self.assets = {
            route: ((folder / name).read_bytes(), mime) for route, (name, mime) in _ASSETS.items()
        }
        super().__init__(("127.0.0.1", 0), _Request)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host
        # URL fragments stay in the browser. The page removes it from history.
        self.url = f"{self.origin}/#{self.token}"


class _Request(BaseHTTPRequestHandler):
    server: CockpitServer
    timeout: ClassVar[int] = 10

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _reply(self, status: int, data: bytes = b"", mime: str = "text/plain") -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        try:
            self.end_headers()
            self.wfile.write(data)
        except ConnectionError:
            # Closing a tab during refresh does not cancel the work.
            self.close_connection = True

    def do_GET(self) -> None:
        if self.headers.get_all("Host") != [self.server.host]:
            return self._reply(403)
        asset = self.server.assets.get(self.path)
        if asset is None:
            return self._reply(404)
        self._reply(200, *asset)

    def do_POST(self) -> None:
        ui = self.server
        if (
            self.headers.get_all("Host") != [ui.host]
            or self.headers.get_all("Origin") != [ui.origin]
            or not secrets.compare_digest(
                self.headers.get("Authorization", "").encode(), ("Bearer " + ui.token).encode()
            )
        ):
            return self._reply(403)
        if self.path not in ("/api/today", "/api/report"):
            return self._reply(404)
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            return self._reply(400)
        if not 0 <= length <= 4096 or self.headers.get("Transfer-Encoding"):
            return self._reply(400)
        body = self.rfile.read(length)
        # A browser can pre-open idle connections. Serve these independently,
        # but run the synchronous local services once per explicit action.
        with ui.lock:
            try:
                if self.path == "/api/today":
                    ui.view = None
                    ui.view = cockpit.overview(ui.repo, offline=ui.offline, quota=ui.quota)
                    payload = ui.view.model_dump_json()
                elif ui.view is not None:
                    project = ReportRequest.model_validate_json(body).project
                    payload = cockpit.report(ui.view, project).model_dump_json()
                else:
                    return self._reply(409)
            except registration.PERSONAL_ERRORS:
                return self._reply(400)
            except Exception:
                # The HTTP boundary cannot echo a provider traceback or its payload.
                return self._reply(500)
        self._reply(200, payload.encode(), "application/json")
