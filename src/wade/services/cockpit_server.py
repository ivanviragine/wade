"""A short-lived loopback origin for a single developer, with no request logging."""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue
from typing import ClassVar

from wade.models.cockpit import Click, Operation, Outcome, Overview, ReportRequest
from wade.services import approval, cockpit, cockpit_actions, registration
from wade.utils.templates import get_templates_dir

_ASSETS = {
    "/": ("templates/cockpit/index.html", "text/html"),
    "/app.css": ("templates/cockpit/app.css", "text/css"),
    "/app.js": ("templates/cockpit/app.js", "text/javascript"),
    "/wade.png": ("assets/wade.png", "image/png"),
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
        self.account_lock = threading.Lock()
        self.operator: Queue[Operation] | None = None
        self.results: dict[str, Outcome] = {}
        self.result_lock = threading.Lock()
        root = get_templates_dir().parent
        self.assets = {
            route: ((root / name).read_bytes(), mime) for route, (name, mime) in _ASSETS.items()
        }
        super().__init__(("127.0.0.1", 0), _Request)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host
        # URL fragments stay in the browser. The page removes it from history.
        self.url = f"{self.origin}/#{self.token}"

    def run(self, execute: Callable[[Operation], Outcome]) -> None:
        """One foreground operator owns the terminal, independently of the HTTP connection."""
        if self.offline or not approval.can_confirm():
            return self.serve_forever()
        self.operator = Queue(maxsize=1)
        thread = threading.Thread(target=self.serve_forever, daemon=True)
        thread.start()
        try:
            while True:
                request = self.operator.get()
                result = execute(request)
                with self.result_lock:
                    self.results[request.control.id] = result
        finally:
            self.shutdown()
            thread.join()

    def act(self, click: Click) -> Outcome:
        """Called under the view lock. Do not queue a second terminal owner."""
        assert self.view is not None
        op = cockpit_actions.select(self.view, click)
        if local := cockpit_actions.local_action(op):
            return local
        with self.result_lock:
            if click.id in self.results:
                return self.results[click.id]
            if self.operator is not None and not any(r.running for r in self.results.values()):
                # A second action may finish before another tab has read its result.
                if len(self.results) >= 16:
                    del self.results[next(iter(self.results))]
                self.results[click.id] = Outcome(
                    message="Continue in the wade ui terminal. You can close this tab.",
                    running=True,
                )
                self.operator.put_nowait(op)
                return self.results[click.id]
        return Outcome(
            message="Continue in a separate interactive terminal.",
            command=cockpit_actions.continuation(op),
        )


class _Request(BaseHTTPRequestHandler):
    server: CockpitServer
    timeout: ClassVar[int] = 10

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _reply(self, status: int, data: bytes = b"", mime: str = "text/plain") -> None:
        self.send_response(status)
        if not mime.startswith("image/"):
            mime += "; charset=utf-8"
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "connect-src 'self'; frame-src http://127.0.0.1:*; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'",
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
        if self.path not in (
            "/api/today",
            "/api/report",
            "/api/accounts",
            "/api/action",
            "/api/progress",
        ):
            return self._reply(404)
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            return self._reply(400)
        if not 0 <= length <= 4096 or self.headers.get("Transfer-Encoding"):
            return self._reply(400)
        body = self.rfile.read(length)
        if self.path == "/api/accounts":
            # Account reads take no browser-selected arguments or project context.
            # A slow native client must not block the writer or queue more probes.
            if body != b"{}":
                return self._reply(400)
            if ui.offline or ui.view is None or not ui.account_lock.acquire(blocking=False):
                return self._reply(409)
            try:
                payload = cockpit.accounts(offline=ui.offline).model_dump_json()
            except Exception:
                return self._reply(503)
            finally:
                ui.account_lock.release()
            return self._reply(200, payload.encode(), "application/json")
        # A browser can pre-open idle connections. Serve these independently,
        # but run the synchronous local services once per explicit action.
        # Reading the terminal result needn't wait for a tracker or report.
        with ui.result_lock if self.path == "/api/progress" else ui.lock:
            try:
                if self.path == "/api/today":
                    ui.view = None
                    ui.view = cockpit.overview(ui.repo, offline=ui.offline, quota=ui.quota)
                    payload = ui.view.model_dump_json()
                elif self.path == "/api/progress":
                    outcome = ui.results.get(Click.model_validate_json(body).id)
                    if not outcome:
                        return self._reply(409)
                    payload = outcome.model_dump_json()
                elif ui.view is None:
                    return self._reply(409)
                elif self.path == "/api/action":
                    payload = ui.act(Click.model_validate_json(body)).model_dump_json()
                else:
                    project = ReportRequest.model_validate_json(body).project
                    payload = cockpit.report(ui.view, project).model_dump_json()
            except registration.PERSONAL_ERRORS:
                return self._reply(400)
            except Exception:
                # The HTTP boundary cannot echo a provider traceback or its payload.
                return self._reply(500)
        self._reply(200, payload.encode(), "application/json")
