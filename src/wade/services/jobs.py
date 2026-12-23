"""Run browser actions in processes that outlive the page and the server.

The server creates a record and starts its process. From then on only that
process writes the record. Everyone else leaves a private request beside it.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from wade.models.job import Answer, Fact, Job, JobRequest, JobTerminal, Question
from wade.models.run import PlanRun, Run
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_JOBS = ("delivery", "jobs")
_REQUESTS = ("delivery", "job-requests")
_TICKETS = ("delivery", "job-terminals")
_LIMIT = 1024 * 1024
_STARTING = timedelta(seconds=20)
_KEEP = timedelta(days=7)

Receipt = Literal["accepted", "answered", "stale"]


class JobError(ValueError):
    """The action could not be started or recorded."""


class Stopped(KeyboardInterrupt):
    """The developer stopped this job. Unwinds like Ctrl+C in a terminal."""


# At most one per process, set only by services/job_worker.py.
_current: Job | None = None
_finish = threading.Event()


def _name(job_id: str) -> str:
    return job_id + ".json"


def save(job: Job) -> None:
    job.updated = datetime.now(UTC)
    if not safe_state.atomic_write_state_file(
        job.common, _JOBS, _name(job.id), job.model_dump_json().encode(), max_bytes=_LIMIT
    ):
        raise JobError("Cannot save this action. Check the Git directory and disk space.")


def load(common: Path, job_id: str) -> Job:
    try:
        raw = safe_state.read_state_file_strict(common, _JOBS, _name(job_id), max_bytes=_LIMIT)
        job = Job.model_validate_json(raw)
    except (safe_state.StateFileError, ValidationError):
        raise JobError("Cannot read this action. Refresh to see the current work.") from None
    if job.id != job_id or job.common != common:
        raise JobError("This action belongs to another repository.")
    return job


def history(commons: Iterable[Path]) -> list[Job]:
    found = []
    for common in commons:
        for name in safe_state.list_state_files(common, _JOBS) or ():
            if name.endswith(".json"):
                try:
                    found.append(load(common, name[:-5]))
                except JobError:
                    continue  # A damaged record cannot hide the readable ones.
    return sorted(found, key=lambda job: job.created, reverse=True)


def held(common: Path, job_id: str) -> bool:
    """A process owns this file for its whole life, so a reused PID cannot pose as it."""
    return safe_state.state_file_held(common, _JOBS, job_id + ".lock")


def live(job: Job) -> bool:
    if job.ended:
        return False
    if held(job.common, job.id):
        return True
    return job.state == "starting" and datetime.now(UTC) - job.created < _STARTING


def _discard(job: Job) -> None:
    for directory, name in (
        (_JOBS, _name(job.id)),
        (_JOBS, job.id + ".log"),
        (_JOBS, job.id + ".lock"),
        (_TICKETS, _name(job.id)),
        (_REQUESTS, job.id + ".stop"),
        (_REQUESTS, job.id + ".finish"),
    ):
        safe_state.delete_state_file(job.common, directory, name)


def _command(job: Job) -> list[str]:
    return [sys.executable, "-I", "-m", "wade.services.job_worker", str(job.common), job.id]


def start(request: JobRequest, *, label: str, subject: str, work: str = "") -> Job:
    """The caller has checked the selection and that a developer started the server."""
    project = request.registration
    for old in history([project.common_dir]):
        if not live(old) and datetime.now(UTC) - old.updated > _KEEP:
            _discard(old)
    job = Job(
        project=project.alias,
        label=label,
        subject=subject,
        work=work,
        common=project.common_dir,
        request=request,
    )
    save(job)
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
    # Collect the exit status so a finished job cannot linger as a live PID.
    threading.Thread(target=child.wait, daemon=True).start()
    return job


def _answers(common: Path, job_id: str) -> AbstractContextManager[None]:
    """A late answer cannot slip in while its question is being closed."""
    return file_lock(common / ".wade/delivery/job-requests" / job_id, create_parent=False)


def answer(common: Path, job_id: str, reply: Answer) -> Receipt:
    """The first valid answer wins, whichever tab it came from."""
    name = _name(reply.question)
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


def request(job: Job, action: Literal["stop", "finish"]) -> None:
    """The owner carries this out at a safe point. Never signal a PID read from disk."""
    if not live(job):
        raise JobError("This action already ended.")
    if action == "finish" and not (job.terminal and job.terminal.can_finish):
        raise JobError("There is no open session to finish.")
    if not safe_state.atomic_write_state_file(job.common, _REQUESTS, f"{job.id}.{action}", b"{}"):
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
        if safe_state.delete_state_file(job.common, _REQUESTS, job.id + ".finish"):
            _finish.set()
        if safe_state.delete_state_file(job.common, _REQUESTS, job.id + ".stop"):
            os.kill(os.getpid(), signal.SIGTERM)
            return
        time.sleep(0.3)


@contextmanager
def owned(common: Path, job_id: str) -> Iterator[Job]:
    """Hold the job for this process's life and turn a stop into normal cleanup."""
    global _current

    def stop(number: int, frame: object) -> None:
        # A second signal must not interrupt the cleanup already under way.
        # SIG_IGN would also protect the tools this process still has to close.
        signal.signal(signal.SIGTERM, lambda *_: None)
        raise Stopped

    with safe_state.hold_state_file(common, _JOBS, job_id + ".lock"):
        job = load(common, job_id)
        if job.owner or job.state != "starting":
            raise JobError("This action already ran.")
        previous = signal.signal(signal.SIGTERM, stop)
        _current = job
        try:
            job.owner = os.getpid()
            job.state = "working"
            save(job)
            threading.Thread(target=_watch, args=(job,), daemon=True).start()
            yield job
        finally:
            _current = None
            _finish.clear()
            job.question = job.terminal = None
            save(job)
            signal.signal(signal.SIGTERM, previous)


def ask(question: Question) -> Answer:
    """Wait for as long as the developer needs. Closing the page changes nothing."""
    job = _current
    assert job
    job.question = question
    job.state = "waiting"
    save(job)
    name = _name(question.id)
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


def show(facts: tuple[Fact, ...]) -> None:
    """Keep the full launch summary beside the question that approves it."""
    if _current:
        _current.facts = facts
        save(_current)


def attach(record: Run | PlanRun) -> str | None:
    """Link delivery work to this job. A CLI takeover clears the link."""
    if not _current:
        return None
    if isinstance(record, Run):
        _current.run_id = record.id
    else:
        _current.plan_id = record.id
    save(_current)
    return _current.id


def finishing() -> bool:
    """True once after the developer asks to close the open tool."""
    if not _finish.is_set():
        return False
    _finish.clear()
    return True


@contextmanager
def terminal(ticket: str, pid: int, cwd: Path, *, can_finish: bool) -> Iterator[None]:
    """Offer one live child to the browser until its owner closes it."""
    job = _current
    assert job
    if not safe_state.atomic_write_state_file(
        job.common, _TICKETS, _name(job.id), ticket.encode(), max_bytes=4096
    ):
        raise JobError("Cannot connect the browser terminal. Check the Git directory.")
    _finish.clear()
    job.terminal = JobTerminal(pid=pid, cwd=cwd, can_finish=can_finish)
    save(job)
    try:
        yield
    finally:
        job.terminal = None
        save(job)
        safe_state.delete_state_file(job.common, _TICKETS, _name(job.id))
