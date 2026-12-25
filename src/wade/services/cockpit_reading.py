"""Answer what a page asks to read: formatted text, changed lines, failed checks, editors."""

from __future__ import annotations

from pydantic import BaseModel, ValidationError

from wade.config.loader import ConfigError
from wade.models.cockpit import Overview
from wade.models.reading import READ, ReadChecks, ReadEditors, ReadFile, ReadText
from wade.services import cockpit, editors, rich_text


def respond(view: Overview | None, body: bytes) -> BaseModel:
    try:
        request = READ.validate_json(body)
    except ValidationError:
        raise ConfigError("Refresh this page and try again.") from None
    if isinstance(request, ReadText):
        return rich_text.read(request.text)
    if isinstance(request, ReadEditors):
        return editors.installed()
    if view is None:
        raise ConfigError("Refresh this work first.")
    if isinstance(request, ReadFile):
        return cockpit.patch(view, request)
    if isinstance(request, ReadChecks):
        return cockpit.failed_checks(view, request)
    return cockpit.open_folder(view, request)
