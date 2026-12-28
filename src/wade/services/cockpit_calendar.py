"""Connect the primary Google calendar from the page, as `wade calendar` does in a terminal."""

from __future__ import annotations

import hashlib
import shlex
import sys
from pathlib import Path

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.models.availability import DesktopClient
from wade.models.cockpit_calendar import (
    REQUEST,
    CalendarOperation,
    CalendarPanel,
    ConnectCalendar,
    ReadCalendar,
)
from wade.models.cockpit_launch import Ready
from wade.models.job import Fact
from wade.services import approval, availability, jobs
from wade.services.personal import PersonalError

_CONNECT = ("calendar", "connect", "--credentials", "FILE")


def _panel() -> CalendarPanel:
    try:
        return CalendarPanel(saved=availability.connected())
    except PersonalError:
        return CalendarPanel(
            saved=False, problem="WADE cannot read the saved connection. Connect it again."
        )


def respond(body: bytes, *, offline: bool) -> CalendarPanel | Ready:
    try:
        request = REQUEST.validate_json(body)
    except ValidationError:
        raise ConfigError("Choose the downloaded Google Desktop app JSON file.") from None
    if isinstance(request, ReadCalendar):
        return _panel()
    leaving = request.action == "disconnect"
    if offline and not leaving:
        raise ConfigError("Run wade ui online to connect a calendar.")
    material = None
    if isinstance(request, ConnectCalendar):
        # Only what the sign-in needs. The rest of the file goes nowhere.
        material = availability.desktop(request.file.encode()).model_dump_json()
    elif not _panel().saved:
        raise ConfigError("No calendar is connected on this computer.")
    home = Path.home()
    words = ("calendar", "disconnect") if leaving else _CONNECT
    return Ready(
        request=CalendarOperation(
            root=home,
            common_dir=home,
            action=request.action,
            order=hashlib.sha256(material.encode()).hexdigest() if material else None,
        ),
        material=material,
        label="Disconnect calendar" if leaving else "Connect calendar",
        subject="Google Calendar",
        command=shlex.join([sys.executable, "-I", "-m", "wade", *words]),
        first="" if leaving else "Replace FILE with the path of your client file.",
    )


def perform(op: CalendarOperation) -> str:
    """Runs in the job. The developer approves here first, and then in their Google account."""
    if op.action == "disconnect":
        if not availability.disconnect():
            raise jobs.DeclinedError("Cancelled. Your calendar stays connected.")
        return (
            "Disconnected on this computer. "
            "To withdraw the permission too, remove it in your Google Account."
        )
    client = (
        DesktopClient.model_validate_json(jobs.material(op.order))
        if op.order
        else availability.client()
    )
    jobs.show(
        (
            Fact(
                label="Reads",
                value="When your primary calendar is busy. No titles, guests or places.",
            ),
            Fact(label="Google client", value=client.client_id),
            Fact(
                label="Keeps",
                value="This client and its permission, in a private file in ~/.wade/personal.",
            ),
        )
    )
    if not approval.confirm_action(
        "Connect your primary Google calendar?", shlex.join(["wade", *_CONNECT])
    ):
        raise jobs.DeclinedError("Cancelled. No calendar connected.")
    availability.connect(client, jobs.sign_in)
    return "Google Calendar connected. Today shows the time you have left."
