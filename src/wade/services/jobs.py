"""Run browser actions in processes that outlive the page and the server.

The server creates a record and starts its process. From then on only that
process writes the record. Everyone else leaves a private request beside it.
"""

from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from wade.models.activity import Registration
from wade.models.cockpit_ask import AskOperation
from wade.models.cockpit_calendar import CalendarOperation
from wade.models.cockpit_projects import AddOperation
from wade.models.cockpit_settings import GuideSetup, SetupOperation
from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.job import (
    Answer,
    Fact,
    Job,
    JobRequest,
    JobTerminal,
    PlanOperation,
    Question,
    Request,
    TaskOperation,
)
from wade.models.run import PlanRun, Run
from wade.models.stage import WorkflowStage
from wade.utils import safe_state

_JOBS = ("delivery", "jobs")
_REQUESTS = ("delivery", "job-requests")
_TICKETS = ("delivery", "job-terminals")
_MATERIAL = 4_500_000  # Imported plans can be larger than any record.
_STARTING = timedelta(seconds=20)
_KEEP = timedelta(days=7)

Receipt = Literal["accepted", "answered", "stale"]


class JobError(ValueError):
    """The action could not be started or recorded."""


class DeclinedError(JobError):
    """The developer said no, so nothing changed."""


class Stopped(KeyboardInterrupt):
    """The developer stopped this job. Unwinds like Ctrl+C in a terminal."""


# Nobody rewrites an ended record, so open pages needn't read it again.
_ended: dict[Path, dict[str, Job]] = {}

# At most one per process, set only by services/job_worker.py.
_current: Job | None = None
_shielded = False  # A change that spans several files is being written.
_deferred = False  # A stop arrived meanwhile.


def _name(job_id: str) -> str:
    return job_id + ".json"


def save(job: Job) -> None:
    job.updated = datetime.now(UTC)
    # An older WADE can still read a record that uses none of the newer fields.
    # A settings change has a required alias that can be null.
    data = job.model_dump_json(exclude_none=not isinstance(job.request, SetupOperation)).encode()
    if not safe_state.atomic_write_state_file(
        job.common, _JOBS, _name(job.id), data, max_bytes=len(data)
    ):
        raise JobError("Cannot save this action. Check the Git directory and disk space.")


def load(common: Path, job_id: str) -> Job:
    try:
        raw = safe_state.read_state_file_strict(common, _JOBS, _name(job_id), max_bytes=sys.maxsize)
        job = Job.model_validate_json(raw)
    except (safe_state.StateFileError, ValidationError):
        raise JobError("Cannot read this action. Refresh to see the current work.") from None
    if job.id != job_id or job.common != common:
        raise JobError("This action belongs to another repository.")
    return job


def history(commons: Iterable[Path]) -> list[Job]:
    found = []
    for common in commons:
        kept = _ended.get(common, {})
        ended = {}
        for name in safe_state.list_state_files(common, _JOBS) or ():
            if name.endswith(".json"):
                try:
                    job = kept.get(name) or load(common, name[:-5])
                except JobError:
                    continue  # A damaged record cannot hide the readable ones.
                found.append(job)
                if job.ended:
                    ended[name] = job
        _ended[common] = ended
    return sorted(found, key=lambda job: job.created, reverse=True)


def held(common: Path, job_id: str) -> bool:
    """A process owns this file for its whole life, so a reused PID cannot pose as it."""
    return safe_state.state_file_held(common, _JOBS, job_id + ".lock")


def _starting(job: Job) -> bool:
    return job.state == "starting" and datetime.now(UTC) - job.created < _STARTING


def live(job: Job) -> bool:
    # Read the clock first. A worker that claimed this job before the deadline already
    # owns its file by the time an expired starting record is checked.
    return not job.ended and (_starting(job) or held(job.common, job.id))


def _claim_live(job: Job) -> bool:
    if job.ended or _starting(job):
        return not job.ended
    try:
        return safe_state.state_file_held(job.common, _JOBS, job.id + ".lock", strict=True)
    except safe_state.StateFileError as exc:
        if job.state == "starting" and isinstance(exc.__cause__, FileNotFoundError):
            return False
        raise JobError("Cannot verify who owns this task action.") from None


def check(job: Job) -> tuple[Job, bool]:
    """The record to believe, and whether the action still runs.

    An action saves its result before it lets go of its file. One that is gone without a
    result may only have ended after we read its record, so read that once more.
    """
    if not (running := live(job)) and not job.ended:
        with suppress(JobError):
            job = load(job.common, job.id)
    return job, running


def _discard(job: Job) -> None:
    """Every file starts with its job's ID, including an answer that was never read."""
    for directory in (_REQUESTS, _TICKETS, _JOBS):
        for name in safe_state.list_state_files(job.common, directory) or ():
            if name.startswith(job.id):
                safe_state.delete_state_file(job.common, directory, name)


def _command(job: Job) -> list[str]:
    return [sys.executable, "-I", "-m", "wade.services.job_worker", str(job.common), job.id]


def _place(
    request: Request,
) -> Registration | SetupOperation | AskOperation | CalendarOperation | AddOperation:
    if isinstance(request, SetupOperation | AskOperation | CalendarOperation | AddOperation):
        return request
    return request.registration


def local(request: Request) -> bool:
    """Settings on this computer need no network and move no delivery forward."""
    if isinstance(request, CalendarOperation):
        return request.action == "disconnect"
    if isinstance(request, SetupOperation):
        return not isinstance(request.request, GuideSetup)
    return isinstance(request, AddOperation) or (isinstance(request, AskOperation) and request.save)


def reads(job: Job) -> frozenset[Path]:
    """The repositories that a personal conversation is about. Empty when it names none."""
    return job.request.reads if isinstance(job.request, AskOperation) else frozenset()


def launching(common: Path) -> AbstractContextManager[None]:
    """Two servers look and start as a single step."""
    return safe_state.hold_state_file(common, _JOBS, "launch.lock")


def _start_claim(task: TaskKey) -> str:
    return f"start {task.model_dump_json()}"


def _claims(request: Request) -> set[str]:
    """The work that only one action may own. A task keeps its key when its list changes."""
    if isinstance(request, CalendarOperation):
        return {"calendar"}  # Two sign-ins would replace each other's result.
    if isinstance(request, AddOperation):
        return {"repositories"}  # The second one would find a registry it did not show.
    if isinstance(request, SetupOperation) and isinstance(request.request, GuideSetup):
        return {"guided setup"}
    if isinstance(request, SetupOperation | TaskOperation | AskOperation):
        return set()
    owned = request.run_id if isinstance(request, JobRequest) else request.plan_id
    found = {owned} if owned else set()
    if isinstance(request, JobRequest) and request.session:
        # Two tools would edit the same files. Several deliveries can share a plan's folder.
        return found | {f"session {request.session.folder}"}
    if owned:
        if isinstance(request, JobRequest) and request.kind == "resume" and request.task:
            found.add(_start_claim(request.task))
        return found
    if request.task:
        # Delivering existing work starts the same task.
        kind = "start" if request.kind == "adopt" else request.kind
        claim = (
            _start_claim(request.task)
            if kind == "start"
            else (f"{kind} {request.task.model_dump_json()}")
        )
        found.add(claim)
    if isinstance(request, JobRequest) and (source := request.source):
        # The same changes must not become two deliveries, whichever task each one names.
        found.add(f"adopt {source.pr or source.path}")
    return found


def _pull_claim(pull: PullRequestKey) -> str:
    return f"adopt PR {pull.model_dump_json()}"


def _job_claims(job: Job) -> set[str]:
    claims = _claims(job.request)
    if isinstance(job.request, JobRequest) and job.request.kind == "adopt":
        if job.created_task:
            claims.add(_start_claim(job.created_task))
        if job.adopted_pull:
            claims.add(_pull_claim(job.adopted_pull))
    return claims


def _covers(job: Job, asked: Request) -> bool:
    """Whether approving this action does what was asked, and nothing else."""
    if isinstance(asked, PlanOperation):
        # The plan's version can move on while the same request runs.
        return isinstance(job.request, PlanOperation) and job.request.order == asked.order
    old = job.request
    if isinstance(asked, CalendarOperation | AddOperation):
        return False  # Another file or other repositories, or a disconnect during a sign-in.
    if not isinstance(asked, JobRequest) or not isinstance(old, JobRequest):
        return True
    if asked.accepted and asked.accepted != old.accepted:
        return False
    if asked.kind == "resume":
        # Task ownership can block another start. Only the selected run can answer Resume.
        return asked.run_id is not None and (
            (old.kind == "resume" and old.run_id == asked.run_id)
            or (
                old.kind in ("start", "adopt", "resume", "feedback", "work", "ci", "update")
                and job.run_id == asked.run_id
            )
        )
    if asked.kind in ("start", "adopt"):
        # Its question shows other choices or other changes than the developer picked here.
        return (old.kind, old.choice, old.source) == (asked.kind, asked.choice, asked.source)
    return (old.kind, old.follow_up, old.recipient, old.session) == (
        asked.kind,
        asked.follow_up,
        asked.recipient,
        asked.session,
    )


def _launch_history(common: Path) -> Iterator[Job]:
    """Require readable launch state when proving a task has no competing start."""
    try:
        names = safe_state.list_state_files_strict(common, _JOBS)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return
        raise JobError("Cannot verify running actions in a registered repository.") from None
    kept = _ended.setdefault(common, {})
    for name in names:
        if name.endswith(".json") and name not in kept:
            job = load(common, name[:-5])
            if job.ended:
                kept[name] = job
            else:
                yield job


def _adopting(request: Request | None) -> PullRequestKey | None:
    if isinstance(request, JobRequest) and request.kind == "adopt" and request.source:
        return request.source.pull
    return None


def _different_adoption(job: Job, pull: PullRequestKey | None) -> bool:
    current = job.adopted_pull or _adopting(job.request)
    return bool(current and pull and current != pull)


def _elsewhere_claimed(common: Path, claim: str, pull: PullRequestKey | None = None) -> bool:
    from wade.services import personal

    return any(
        claim in _job_claims(job) and not _different_adoption(job, pull) and _claim_live(job)
        for project in personal.registry().projects
        if project.common_dir != common
        for job in _launch_history(project.common_dir)
    )


def require_task_available(
    common: Path, task: TaskKey, *, adopting: PullRequestKey | None = None
) -> None:
    """The caller holds the common launch lock used by all registered delivery entry points."""
    from wade.services.delivery import records

    if _elsewhere_claimed(common, _start_claim(task), adopting) or records.active_task_elsewhere(
        common, task, adopting=adopting
    ):
        raise JobError(
            "Another repository is already starting this task. Open that action to continue."
        )


def launch(
    request: Request,
    *,
    label: str,
    subject: str,
    work: str = "",
    material: bytes | None = None,
    verify: Callable[[], None] | None = None,
) -> Job:
    """A second click on the same work joins the action that already owns it."""
    common = _place(request).common_dir
    claims = _claims(request)
    task = next((claim for claim in claims if claim.startswith("start ")), None)
    home = Path.home()
    with ExitStack() as held:
        if task:
            held.enter_context(launching(home))
        if not task or common != home:
            held.enter_context(launching(common))
        if verify:
            verify()
        checked = _launch_history(common) if task else history([common])
        for job in checked:
            owns_task = task is not None and task in _job_claims(job)
            if not (_claim_live(job) if owns_task else live(job)):
                if job.state == "starting":
                    _never_started(job)  # A slow process must not run beside its replacement.
                continue
            # A double click joins the first request. An open conversation has moved on from it.
            if job.request == request and not (isinstance(request, AskOperation) and job.terminal):
                return job
            overlap = claims & {job.run_id, job.plan_id, *_job_claims(job)}
            if overlap:
                if not _covers(job, request):
                    # Its question is about something else.
                    kept = "text is" if isinstance(request, PlanOperation) else "choices are"
                    raise JobError(
                        f"Another action already works on this: {job.label}. "
                        f"Finish it first. Your {kept} kept."
                    )
                return job
        if task and isinstance(request, JobRequest) and request.task:
            require_task_available(common, request.task, adopting=_adopting(request))
        return start(request, label=label, subject=subject, work=work, material=material)


def _never_started(job: Job) -> None:
    job.state = "failed"
    job.message = "WADE could not start this action. Run wade status in a terminal."
    save(job)
    _forget(job)


def _reap(child: subprocess.Popen[bytes], job: Job) -> None:
    """Collect the exit status. A process that never claimed its job cannot report itself."""
    child.wait()
    with suppress(JobError):
        latest = load(job.common, job.id)
        if latest.owner is None and not latest.ended:
            _never_started(latest)
        _forget(latest)  # Its process may have died before it could.


def start(
    request: Request, *, label: str, subject: str, work: str = "", material: bytes | None = None
) -> Job:
    """The caller has checked the selection and that a developer started the server."""
    project = _place(request)
    for old in history([project.common_dir]):
        if live(old):
            continue
        _forget(old)
        if datetime.now(UTC) - old.updated > _KEEP:
            _discard(old)
    if isinstance(request, CalendarOperation | AddOperation):
        name = "Personal"
    else:
        name = "All repositories" if isinstance(request, AskOperation) else project.root.name
    job = Job(
        project=(project.about if isinstance(project, AskOperation) else project.alias) or name,
        label=label,
        subject=subject,
        work=work,
        common=project.common_dir,
        request=request,
    )
    save(job)  # First, so its text always has a record that cleans it up.
    if material is not None and not safe_state.atomic_write_state_file(
        job.common, _REQUESTS, _supplied(job.id), material, max_bytes=_MATERIAL
    ):
        _discard(job)
        raise JobError("Cannot save this request. Check the Git directory and disk space.")
    log = job.common / ".wade" / Path(*_JOBS) / (job.id + ".log")
    try:
        with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
            child = subprocess.Popen(
                _command(job),
                cwd=project.root,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
                start_new_session=True,
            )
    except OSError:
        _discard(job)
        raise JobError("Cannot start this action. Check the repository folder.") from None
    threading.Thread(target=_reap, args=(child, job), daemon=True).start()
    return job


def _supplied(job_id: str) -> str:
    return job_id + "-material.json"


def _forget(job: Job) -> bool:
    """A Google client is a credential. Its copy goes once it was read or the action ended."""
    if not isinstance(job.request, CalendarOperation):
        return True
    safe_state.delete_state_file(job.common, _REQUESTS, _supplied(job.id))
    return _supplied(job.id) not in (safe_state.list_state_files(job.common, _REQUESTS) or ())


def material(digest: str) -> bytes:
    """The request text this process was started with, and nothing written since."""
    assert _current
    data = safe_state.read_state_file(
        _current.common, _REQUESTS, _supplied(_current.id), max_bytes=_MATERIAL
    )
    if not _forget(_current):
        raise JobError("Cannot delete the copy of your client file under ~/.wade. Remove it there.")
    if data is None or hashlib.sha256(data).hexdigest() != digest:
        raise JobError("Cannot read this request. Send it again from the page.")
    return data


def _answers(common: Path, job_id: str) -> AbstractContextManager[None]:
    """A late answer cannot slip in while its question is being closed.

    Held beside the record. Two servers can disagree about the temp folder.
    """
    return safe_state.hold_state_file(common, _REQUESTS, job_id + ".lock")


def _reply(job_id: str, question: str) -> str:
    return f"{job_id}-{question}.json"


def answer(common: Path, job_id: str, reply: Answer) -> Receipt:
    """The first valid answer wins, whichever tab it came from."""
    name = _reply(job_id, reply.question)
    with _answers(common, job_id):
        job = load(common, job_id)
        question = job.question
        if not question or question.id != reply.question or not live(job):
            return "stale"
        if not reply.fits(question):
            raise JobError("Check your answer and try again.")
        if safe_state.read_state_file(common, _REQUESTS, name) is not None:
            return "answered"
        if not safe_state.atomic_write_state_file(
            common, _REQUESTS, name, reply.model_dump_json().encode()
        ):
            raise JobError("Could not save your answer. Try again.")
        return "accepted"


def _closing(job_id: str, session: str) -> str:
    """Each tool has its own request, so a late click cannot replace the next one."""
    return f"{job_id}-{session}.finish"


def request(job: Job, action: Literal["stop", "finish"], session: str | None = None) -> None:
    """The owner carries this out at a safe point. Never signal a PID read from disk."""
    if not live(job):
        raise JobError("This action already ended.")
    if action == "finish" and not (
        job.terminal and job.terminal.can_finish and job.terminal.id == session
    ):
        raise JobError("This session is no longer open.")
    name = _closing(job.id, session) if session and action == "finish" else job.id + ".stop"
    if not safe_state.atomic_write_state_file(job.common, _REQUESTS, name, b""):
        raise JobError("Could not send this request. Try again.")


def address(job: Job) -> str | None:
    """Resolve the live terminal again for every attachment."""
    from crossby import api

    if not job.terminal or not live(job):
        return None
    ticket = safe_state.read_state_file(job.common, _TICKETS, _name(job.id), max_bytes=4096)
    if not ticket:
        return None
    return api.terminal_url(ticket.decode(), pid=job.terminal.pid, cwd=job.terminal.cwd)


# Everything below runs inside the job's own process.


def _watch(job: Job) -> None:
    while _current is job:
        stop = safe_state.delete_state_file(job.common, _REQUESTS, job.id + ".stop")
        # Without the repository nobody can answer this action or read its result.
        if stop or not job.common.is_dir():
            os.kill(os.getpid(), signal.SIGTERM)
            return
        time.sleep(0.3)


@contextmanager
def owned(common: Path, job_id: str) -> Iterator[Job]:
    """Hold the job for this process's life and turn a stop into normal cleanup."""
    global _current, _shielded, _deferred

    def stop(number: int, frame: object) -> None:
        global _deferred
        # A second signal must not interrupt the cleanup already under way.
        # SIG_IGN would also protect the tools this process still has to close.
        signal.signal(signal.SIGTERM, lambda *_: None)
        if _shielded:
            _deferred = True
            return
        raise Stopped

    with safe_state.hold_state_file(common, _JOBS, job_id + ".lock"):
        with launching(common):  # A server may be replacing a process that took too long.
            job = load(common, job_id)
            if job.owner or job.state != "starting":
                raise JobError("This action already ran.")
            if datetime.now(UTC) - job.created >= _STARTING and any(
                claim.startswith("start ") for claim in _claims(job.request)
            ):
                _never_started(job)
                raise JobError("This action took too long to start. Try again.")
            job.owner = os.getpid()
            job.state = "working"
            save(job)
        previous = signal.signal(signal.SIGTERM, stop)
        _current = job
        try:
            threading.Thread(target=_watch, args=(job,), daemon=True).start()
            yield job
        except Stopped as exc:
            end(job, exc)
            raise
        finally:
            _current = None
            _shielded = _deferred = False
            job.question = job.terminal = job.sign_in = None
            save(job)
            _forget(job)
            signal.signal(signal.SIGTERM, previous)


def end(job: Job, stopped: KeyboardInterrupt) -> None:
    """A stop can arrive before the work begins, or while its last file is written."""
    if not job.ended:
        job.state = "stopped"
        job.message = str(stopped) or "Stopped. Work preserved."


@contextmanager
def uninterrupted() -> Iterator[None]:
    """Complete a change that spans several files. A stop takes effect right after it."""
    global _shielded
    _shielded = True
    try:
        yield
    finally:
        _shielded = False
    if _deferred:
        raise Stopped("Stopped after this change was saved. Refresh to see it.")


def ask(question: Question) -> Answer:
    """Wait for as long as the developer needs. Closing the page changes nothing."""
    job = _current
    assert job
    job.question = question
    job.state = "waiting"
    save(job)
    name = _reply(job.id, question.id)
    try:
        while True:
            if raw := safe_state.read_state_file(job.common, _REQUESTS, name):
                return Answer.model_validate_json(raw)
            time.sleep(0.2)
    finally:
        with _answers(job.common, job.id):
            job.question = None
            job.state = "working"
            save(job)
            safe_state.delete_state_file(job.common, _REQUESTS, name)


def current() -> Job | None:
    return _current


def show(facts: tuple[Fact, ...], stages: tuple[WorkflowStage, ...] = ()) -> None:
    """Keep the full launch summary beside the question that approves it."""
    if _current:
        offered = _current.model_copy(update={"facts": facts, "stages": stages})
        save(offered)
        _current.facts, _current.stages, _current.updated = facts, stages, offered.updated


def sign_in(url: str | None) -> None:
    """Show where to approve. The link works once, and only until the other service answers."""
    if _current:
        _current.sign_in = url
        save(_current)


def on_branch(name: str) -> None:
    """An approval can name a branch before its run exists. Exclusions apply already."""
    if _current:
        _current.branch = name
        save(_current)


def created(task: TaskKey, list_id: str | None, custom_id: str | None = None) -> None:
    """Name the new task before anything else can fail. Exclusions apply to it at once."""
    if _current:
        _current.created_task, _current.created_list = task, list_id
        _current.created_custom_id = custom_id
        save(_current)


def _already_claimed(job: Job, claim: str) -> bool:
    return any(
        other.id != job.id and claim in _job_claims(other) and _claim_live(other)
        for other in _launch_history(job.common)
    ) or _elsewhere_claimed(job.common, claim)


def claim_adopted_pull(pull: PullRequestKey) -> None:
    """Adoption from a local branch and from a PR claim the same published work."""
    if (job := _current) is not None:
        with launching(Path.home()):
            if _already_claimed(job, _pull_claim(pull)):
                raise JobError("Another action is already adopting this pull request.")
            job.adopted_pull = pull
            save(job)


def claim_adopted(task: TaskKey, list_id: str | None) -> None:
    """Publish the new key and reserve delivery. Another checkout may already have it."""
    job = _current
    if not job:
        return
    claim = _start_claim(task)
    with launching(Path.home()):
        try:
            conflict = _already_claimed(job, claim)
            if not conflict:
                require_task_available(job.common, task, adopting=job.adopted_pull)
        finally:
            # The tracker committed this task even if its delivery cannot proceed.
            created(task, list_id)
        if conflict:
            raise JobError("Another action is already starting the task created for this adoption.")


def attach(record: Run | PlanRun) -> str | None:
    """Link delivery work to this job. A CLI takeover clears the link."""
    if not _current:
        return None
    if isinstance(record, Run):
        _current.run_id = record.id
        _current.branch = record.branch
    else:
        _current.plan_id = record.id
    save(_current)
    return _current.id


def applied() -> None:
    """The plan holds the developer's edit. Owning a plan comes earlier and can still fail."""
    if _current:
        _current.applied = True
        save(_current)


def finishing() -> bool:
    """Whether the developer asked to close the open tool."""
    job = _current
    if not job or not job.terminal:
        return False
    name = _closing(job.id, job.terminal.id)
    return safe_state.read_state_file(job.common, _REQUESTS, name) is not None


@contextmanager
def terminal(ticket: str, pid: int, cwd: Path, *, can_finish: bool) -> Iterator[None]:
    """Offer one live child to the browser until its owner closes it."""
    job = _current
    assert job
    if not safe_state.atomic_write_state_file(
        job.common, _TICKETS, _name(job.id), ticket.encode(), max_bytes=4096
    ):
        raise JobError("Cannot connect the browser terminal. Check the Git directory.")
    job.terminal = JobTerminal(pid=pid, cwd=cwd, can_finish=can_finish)
    save(job)
    session = job.terminal.id
    try:
        yield
    finally:
        job.terminal = None
        save(job)
        safe_state.delete_state_file(job.common, _TICKETS, _name(job.id))
        safe_state.delete_state_file(job.common, _REQUESTS, _closing(job.id, session))
