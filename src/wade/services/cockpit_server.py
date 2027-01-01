"""A short-lived loopback origin for a single developer, with no request logging."""

from __future__ import annotations

import secrets
import threading
from collections import deque
from collections.abc import Collection, Iterator
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

from crossby import api
from pydantic import BaseModel

from wade.config.loader import ConfigError
from wade.models.brief import Brief, BriefRequest
from wade.models.cockpit import (
    Click,
    GuideRequest,
    JobAnswer,
    JobCommand,
    JobQuery,
    Outcome,
    Overview,
    ReportRequest,
    StandupRequest,
    TodayRequest,
)
from wade.models.cockpit_ask import AskOperation
from wade.models.cockpit_launch import Ready, Selected
from wade.models.cockpit_projects import ProjectPanel
from wade.models.cockpit_settings import GuideSetup, SetupOperation, StatusRequest
from wade.models.page import PageChange
from wade.models.reading import FailedChecks
from wade.services import (
    ask_chat,
    briefing,
    cockpit,
    cockpit_actions,
    cockpit_ask,
    cockpit_calendar,
    cockpit_launch,
    cockpit_plans,
    cockpit_projects,
    cockpit_reading,
    cockpit_reviews,
    cockpit_settings,
    cockpit_targets,
    cockpit_tasks,
    comment_advice,
    heads_up,
    job_alerts,
    job_views,
    jobs,
    linked_sessions,
    page_settings,
    personal,
    registration,
    repo_groups,
    usage_alerts,
    visits,
)
from wade.services.account_limits import Limits
from wade.services.delivery.records import DeliveryError
from wade.services.jobs import JobError
from wade.services.project_setup import SETUP_ERRORS
from wade.utils.templates import get_templates_dir

_ASSETS = {
    "/": ("templates/cockpit/index.html", "text/html"),
    "/app.css": ("templates/cockpit/app.css", "text/css"),
    "/settings.css": ("templates/cockpit/settings.css", "text/css"),
    "/chat.css": ("templates/cockpit/chat.css", "text/css"),
    **{
        f"/{name}.js": (f"templates/cockpit/{name}.js", "text/javascript")
        for name in (
            "add",
            "ai",
            "alerts",
            "api",
            "app",
            "brief",
            "calendar",
            "chat",
            "setup-chat",
            "checks",
            "check",
            "diff",
            "dom",
            "editor",
            "evidence",
            "find",
            "graph",
            "jobs",
            "launch",
            "outline",
            "pick",
            "projects",
            "scope",
            "sessions",
            "ask",
            "place",
            "plans",
            "recipes",
            "rich",
            "settings",
            "state",
            "tasks",
            "terminal",
            "today",
            "usage",
            "work",
        )
    },
    "/wade.png": ("assets/wade.png", "image/png"),
}


_JOBS = ("/api/jobs", "/api/answer", "/api/job")
_WORK = (
    "/api/plans",
    "/api/projects",
    "/api/tasks",
    "/api/launch",
    "/api/ask",
    "/api/chat",
    "/api/alerts",
    "/api/calendar",
    "/api/check",
    "/api/comments",
    "/api/reviews",
    "/api/read",
    "/api/sessions",
)
_LIMITS = {
    "/api/today": 64 * 1024,
    "/api/standup": 4096,
    "/api/page": 4096,
    "/api/projects": 512 * 1024,  # Many repositories in long folders.
    "/api/brief": 64 * 1024,
    "/api/report": 4096,
    "/api/guide": 4096,
    "/api/feedback": 4096,
    "/api/accounts": 4096,
    "/api/action": 256 * 1024,  # A long description of more work, escaped.
    "/api/jobs": 4096,
    "/api/job": 4096,
    "/api/answer": 256 * 1024,  # A long written answer, escaped.
    "/api/settings": 64 * 1024,
    "/api/plans": 4_500_000,  # A complete imported plan, escaped.
    "/api/tasks": 512 * 1024,  # A long description, escaped.
    "/api/launch": 64 * 1024,
    "/api/ask": 64 * 1024,
    "/api/read": 3 * 1024 * 1024,  # A long plan to format, escaped.
    "/api/alerts": 4096,
    "/api/check": 4096,
    "/api/reviews": 4096,
    "/api/sessions": 16 * 1024,
    "/api/comments": 64 * 1024,  # A long reply, escaped.
    "/api/calendar": 64 * 1024,
    "/api/chat": 2 * 1024 * 1024,  # Eight exchanges and one draft, including JSON escaping.
    "/api/status": 4096,
}


class CockpitServer(ThreadingHTTPServer):
    """Use a random port and secret for each invocation. Never accept a bind address."""

    def __init__(self, repo: str | None, *, offline: bool, quota: str | None) -> None:
        if repo and repo_groups.is_repository_reference(repo):
            raise personal.PersonalError(
                "Use a registered alias or . with --repo. Use --project for a project."
            )
        self.repo = repo_groups.bound_repository(personal.selection(repo)).repo if repo else None
        self.offline = offline
        self.quota = quota
        self.token = secrets.token_urlsafe(32)
        self.view: Overview | None = None
        self.lock = threading.Lock()
        self.reading = threading.Lock()
        self.account_lock = threading.Lock()
        self.review_lock = threading.Lock()
        self.trials = threading.BoundedSemaphore(3)
        self.limits = Limits()
        self.chat = ask_chat.Chat()
        self.alerts = usage_alerts.Watch(self.limits)
        self.actions = job_alerts.Watch(self.repo)
        self.visits = visits.Log(self.repo)
        self.comments = comment_advice.Desk()
        self.check = heads_up.Watch(self.repo, self.limits, self.actions, refresh=self.refresh)
        # The page has its own prompt and answer channel, even without a parent TTY.
        self.attended = True
        self.hosts = api.pty_supported()
        self.launches = self.hosts and not offline
        # Another tab's refresh must not disable the buttons this one still shows.
        self.earlier: deque[Overview] = deque(maxlen=24)
        self.offered = cockpit_targets.Offered()
        root = get_templates_dir().parent
        self.assets = {
            route: ((root / name).read_bytes(), mime) for route, (name, mime) in _ASSETS.items()
        }
        self.assets["/icons.js"] = (api.icons_script(), "text/javascript")
        super().__init__(("127.0.0.1", 0), _Request)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host
        # URL fragments stay in the browser. The page removes it from history.
        self.url = f"{self.origin}/#{self.token}"

    @contextmanager
    def trial(self) -> Iterator[None]:
        """Reading a task can take minutes, and the page may have moved on. Keep only a few."""
        if not self.trials.acquire(blocking=False):
            raise ConfigError("Earlier previews are still reading. Try again when one finishes.")
        try:
            yield
        finally:
            self.trials.release()

    def service_actions(self) -> None:
        super().service_actions()
        try:
            self.verify_fixed_repository()
        except personal.PersonalError:
            return
        self.actions.tick()
        if not self.offline:
            self.alerts.tick()
            if self.attended:
                self.check.tick()

    def server_close(self) -> None:
        self.chat.stop()
        self.check.stop()
        self.comments.stop()
        super().server_close()

    def verify_fixed_repository(self) -> None:
        if self.repo:
            repo_groups.covered(self.repo)

    def glance(self) -> Overview:
        """What this computer already knows, while the trackers answer the full reading."""
        self.verify_fixed_repository()
        if self.offline:
            return self.refresh()
        view, projects = self.view, cockpit_projects.panel(self.repo)
        if view and cockpit_projects.fits(view, projects):
            return self.now(view, projects, saved=True)
        found, projects = self._read(offline=True, quota=None)
        found = found.model_copy(update={"offline": False, "saved": True})
        with self.lock:
            # Another tab can have finished a full reading meanwhile.
            if self.view is view:
                self.view = found
        return self.now(found, projects)

    def _read(
        self, *, offline: bool, quota: str | None, first: Collection[str] = ()
    ) -> tuple[Overview, ProjectPanel | None]:
        """The work, and the projects of exactly the repositories that it was read from."""
        for _ in range(2):
            view = cockpit.overview(self.repo, offline=offline, quota=quota, first=first)
            self.verify_fixed_repository()
            projects = cockpit_projects.panel(self.repo)
            if cockpit_projects.fits(view, projects):
                return view, projects
        raise ConfigError("Your repositories changed during this reading. Refresh again.")

    def refresh(self, first: Collection[str] = ()) -> Overview:
        # Other tabs keep reading the last view meanwhile, and after a failure. It selects
        # work and proves nothing: each use checks the registration and exclusions again.
        with self.reading:
            view, projects = self._read(offline=self.offline, quota=self.quota, first=first)
            # Today reads again by itself. A click must not wait for GitHub because of that.
            with self.lock:
                if self.view:
                    self.earlier.append(self.view)
                self.view = view
        return self.now(view, projects)

    def now(self, view: Overview, projects: ProjectPanel | None, **more: object) -> Overview:
        """What can change between two readings and costs nothing to know."""
        review_choices = cockpit_reviews.offers(view) if self.attended else {}
        return view.model_copy(
            update={"brief": self.brief(view), "projects": projects, **review_choices, **more}
        )

    def brief(self, view: Overview) -> Brief:
        """Drawn from the last reading and the actions as they are now, so it asks nobody."""
        now = datetime.now(UTC)
        absence = self.visits.absence(now)
        interval = (
            (absence.left, absence.back) if absence and absence.left and absence.back else None
        )
        try:
            running = job_views.recent(self.repo, absence=interval).jobs
        except personal.PersonalError:
            return Brief(registered=view.registered)
        hidden = visits.dismissed()
        told = briefing.brief(
            view.cards, running, hidden=hidden, absence=absence, now=now
        ).model_copy(update={"registered": view.registered})
        if self.offline or not self.attended:
            return told
        found = self.check.shown(view, running, hidden)
        return told.model_copy(update={"heads_up": found, "check": self.check.status()})

    def act(self, click: Click) -> Outcome:
        """Called under the view lock. Work runs in its own process, never in this one."""
        assert self.view is not None
        # Every action checks its exact target again, whichever view offered it.
        op = cockpit_actions.select(self.view, click, self.earlier)
        if op.control.kind in ("move", "status", "plan", "adopt"):
            raise ValueError("This control has its own form.")
        if local := cockpit_actions.local_action(op):
            return local
        if not self.launches:
            message = "Continue in a separate interactive terminal."
            if op.control.kind == "feedback":
                message += (
                    " Choose the findings, threads to resolve and review request again there."
                )
            return Outcome(
                message=message,
                command=cockpit_actions.continuation(op),
            )
        try:
            return Outcome(message=op.control.label, job=cockpit_actions.launch(op).id)
        except JobError as exc:
            return Outcome(message=str(exc), refused=True)

    def setup(self, op: SetupOperation) -> Outcome:
        """Local settings need no network, so an offline page can still change them."""
        if isinstance(op.request, GuideSetup) and not self.launches:
            raise ConfigError(
                "Start wade ui online in an interactive terminal to use guided setup."
            )
        if not self.hosts:
            return Outcome(
                message="Continue in a separate interactive terminal.",
                command=cockpit_settings.continuation(op),
            )
        return Outcome(message="Review these changes.", job=cockpit_settings.launch(op).id)

    def plannable(self, name: str) -> Selected:
        return cockpit_targets.pick(self.offered, self._views(), name, "plan")

    def _views(self) -> tuple[Overview, ...]:
        return (*((self.view,) if self.view else ()), *self.earlier)

    def work(self, path: str, body: bytes) -> BaseModel:
        """Outside the view lock, because Git, GitHub or a tracker can take its time."""
        repo, offered, offline = self.repo, self.offered, self.offline
        result: BaseModel
        if path == "/api/plans":
            result = cockpit_plans.respond(repo, offered, self.plannable, body, offline=offline)
        elif path == "/api/projects":
            result = cockpit_projects.respond(repo, body)
        elif path == "/api/tasks":
            result = cockpit_tasks.respond(repo, offered, body, offline=offline)
        elif path == "/api/ask":
            result = cockpit_ask.respond(repo, body, offline=offline)
        elif path == "/api/sessions":
            if not self.attended:
                raise ConfigError("Run wade ui in your own terminal to see AI sessions.")
            result = linked_sessions.respond(self.view, body)
        elif path == "/api/calendar":
            result = cockpit_calendar.respond(body, offline=offline)
        elif path == "/api/read":
            result = cockpit_reading.respond(self.view, body)
            if isinstance(result, FailedChecks):
                result = self.check.advise(result)
        elif path == "/api/chat":
            if offline or not self.attended:
                raise ConfigError("Run wade ui online in your own terminal to chat.")
            return self.chat.respond(repo, body)
        elif path == "/api/alerts":
            if offline:
                raise ConfigError("Run wade ui online to watch your AI accounts.")
            return self.alerts.respond(body)
        elif path == "/api/reviews":
            if not self.attended:
                raise ConfigError("Start wade ui in your terminal to check reviews.")
            if not self.review_lock.acquire(blocking=False):
                raise ConfigError("Another review check is running. Try again shortly.")
            try:
                return cockpit_reviews.respond(repo, self.view, body, offline=offline)
            finally:
                self.review_lock.release()
        elif path == "/api/comments":
            if offline or not self.attended:
                raise ConfigError("Run wade ui online in your own terminal for this.")
            return self.comments.respond(self.view, body)
        elif path == "/api/check":
            return self.check.respond(body, runs=self.attended and not offline)
        else:
            result = cockpit_launch.respond(self._views(), offered, body, offline=offline)
        return self.begin(result) if isinstance(result, Ready) else result

    def begin(self, ready: Ready) -> Outcome:
        if self.launches or (self.hosts and jobs.local(ready.request)):
            verify = (
                partial(cockpit_ask.verify, ready.request)
                if isinstance(ready.request, AskOperation)
                else None
            )
            job = jobs.launch(
                ready.request,
                label=ready.label,
                subject=ready.subject,
                work=ready.work,
                material=ready.material.encode() if ready.material else None,
                verify=verify,
            )
            return Outcome(message=ready.label, job=job.id)
        if not ready.command:
            raise ConfigError("Run wade ui in your own terminal to send this text. It stays here.")
        message = "Continue in a separate interactive terminal. " + ready.first
        return Outcome(message=message.strip(), command=ready.command)


def _work(ui: CockpitServer, path: str, body: bytes) -> tuple[int, str]:
    """Every refusal here is WADE's own wording. The page keeps the developer's text."""
    try:
        return 200, ui.work(path, body).model_dump_json()
    except SETUP_ERRORS as exc:
        return 400, Outcome(message=str(exc)[:1200]).model_dump_json()


def _control(ui: CockpitServer, path: str, body: bytes) -> Outcome:
    """An earlier server's action can still be waiting. Only an attended one may continue it."""
    reply = JobAnswer.model_validate_json(body) if path == "/api/answer" else None
    request = None if reply else JobCommand.model_validate_json(body)
    if not ui.attended and not (request and request.action == "stop"):
        return Outcome(message="Run wade ui in your own terminal to continue this.", refused=True)
    try:
        if reply:
            return job_views.answer(ui.repo, reply, launches=ui.launches)
        assert request
        return job_views.command(ui.repo, request, launches=ui.launches)
    except (JobError, DeliveryError) as exc:
        # These checks are local, so the wording is WADE's and never a provider's.
        return Outcome(message=str(exc), refused=True)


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
        data, mime = asset
        self._reply(200, page_settings.dress(data) if self.path == "/" else data, mime)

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
        if self.path not in _LIMITS:
            return self._reply(404)
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            return self._reply(400)
        if not 0 <= length <= _LIMITS[self.path] or self.headers.get("Transfer-Encoding"):
            return self._reply(400)
        body = self.rfile.read(length)
        try:
            ui.verify_fixed_repository()
        except personal.PersonalError as exc:
            return self._reply(
                400, Outcome(message=str(exc)).model_dump_json().encode(), "application/json"
            )
        if self.path == "/api/accounts":
            # Account reads take no browser-selected arguments or project context.
            # A slow native client must not block the writer or queue more probes.
            if body != b"{}":
                return self._reply(400)
            if ui.offline or ui.view is None or not ui.account_lock.acquire(blocking=False):
                return self._reply(409)
            try:
                payload = cockpit.accounts(ui.limits.read()).model_dump_json()
            except Exception:
                return self._reply(503)
            finally:
                ui.account_lock.release()
            return self._reply(200, payload.encode(), "application/json")
        if self.path in ("/api/guide", "/api/feedback"):
            # Waiting for GitHub must not hold up a refresh, an action or another tab.
            view = ui.view
            if view is None:
                return self._reply(409)
            try:
                selected = GuideRequest.model_validate_json(body)
                read = cockpit.guide if self.path == "/api/guide" else ui.comments.findings
                payload = read(view, selected).model_dump_json()
            except registration.PERSONAL_ERRORS:
                return self._reply(400)
            except Exception:
                return self._reply(500)
            return self._reply(200, payload.encode(), "application/json")
        if self.path in _WORK:
            try:
                code, payload = _work(ui, self.path, body)
            except Exception:
                return self._reply(500)
            return self._reply(code, payload.encode(), "application/json")
        # A browser can pre-open idle connections. Serve these independently,
        # but run the synchronous local services once per explicit action.
        # Running work needn't wait for a tracker or report.
        trial = self.path == "/api/settings" and cockpit_settings.reads_tracker(body)
        own = trial or self.path in (
            "/api/today",
            "/api/standup",
            "/api/page",
            "/api/brief",
            *_JOBS,
        )
        with nullcontext() if own else ui.lock:
            try:
                if self.path == "/api/today":
                    asked = TodayRequest.model_validate_json(body or b"{}")
                    today = ui.glance() if asked.saved else ui.refresh(asked.first)
                    payload = today.model_dump_json()
                elif self.path == "/api/page":
                    wish = PageChange.model_validate_json(body)
                    payload = page_settings.change(wish).model_dump_json()
                elif self.path == "/api/jobs":
                    query = JobQuery.model_validate_json(body)
                    ui.actions.look(query.viewer, query.watching)
                    if query.watching:
                        ui.visits.look(datetime.now(UTC))
                    shown = job_views.recent(ui.repo, query.open)
                    # The page already polls this route. News needs no request of its own.
                    news = {"alerts": ui.alerts.shown, "checked": ui.check.stamp()}
                    shown = shown.model_copy(update=news)
                    payload = shown.model_dump_json()
                elif self.path in _JOBS:
                    payload = _control(ui, self.path, body).model_dump_json()
                elif ui.view is None:
                    return self._reply(409)
                elif self.path == "/api/standup":
                    selection = StandupRequest.model_validate_json(body or b"{}")
                    payload = cockpit.standup(ui.view, ui.repo, selection).model_dump_json()
                elif self.path == "/api/brief":
                    told = BriefRequest.model_validate_json(body)
                    known = {s.project for s in ui.view.standup.coverage if s.source == "local"}
                    if not known.issuperset(told.projects or ()):
                        return self._reply(400)
                    if told.dismiss:
                        visits.dismiss(told.dismiss)
                    if told.read:
                        marks = {name: ui.view.marks.get(name) for name in told.projects or ()}
                        if told.projects is None:
                            if (
                                told.registered != ui.view.registered
                                or told.registered != repo_groups.mark(personal.registry().projects)
                            ):
                                return self._reply(400)
                        elif marks != told.marks:
                            return self._reply(400)
                        ui.visits.read(
                            datetime.now(UTC),
                            told.read,
                            told.projects,
                            marks=tuple(told.marks.values()) if told.marks else (),
                        )
                    payload = ui.brief(ui.view).model_dump_json()
                elif self.path == "/api/settings":
                    with ui.trial() if trial else nullcontext():
                        result = cockpit_settings.respond(
                            ui.repo,
                            body,
                            offline=ui.offline,
                            launches=ui.launches,
                            attended=ui.attended,
                        )
                    if isinstance(result, SetupOperation):
                        payload = ui.setup(result).model_dump_json()
                    else:
                        payload = result.model_dump_json(exclude_none=True)
                elif self.path == "/api/status":
                    status = cockpit_actions.status(
                        ui.view, StatusRequest.model_validate_json(body)
                    )
                    # Repeating this click checks the task again and finds its status changed.
                    payload = status.model_dump_json()
                elif self.path == "/api/action":
                    payload = ui.act(Click.model_validate_json(body)).model_dump_json()
                else:
                    wanted = ReportRequest.model_validate_json(body)
                    payload = cockpit.report(
                        ui.view, wanted.project, mark=wanted.mark
                    ).model_dump_json()
            except (ConfigError, personal.PersonalError) as exc:
                if self.path == "/api/settings" or (
                    self.path == "/api/status" and isinstance(exc, personal.PersonalError)
                ):
                    error = Outcome(message=str(exc)[:1200]).model_dump_json()
                    return self._reply(400, error.encode(), "application/json")
                return self._reply(400)
            except registration.PERSONAL_ERRORS:
                return self._reply(400)
            except Exception:
                # The HTTP boundary cannot echo a provider traceback or its payload.
                return self._reply(500)
        self._reply(200, payload.encode(), "application/json")
