"""Fail-open personal observation. No Typer, model invocation or remote request."""

from __future__ import annotations

import sys
from contextlib import suppress
from typing import cast

from crossby.hooks import (
    AIToolID,
    HookDecision,
    emit_decision,
    emit_stop_decision,
    output_dialect_for,
    parse_event,
    stop_dialect_for,
)

from wade.models.activity import Host
from wade.services.observer import observe


def main() -> None:
    with suppress(Exception):
        host, expected = sys.argv[1:]
        if host not in ("claude", "codex", "cursor"):
            return
        payload = sys.stdin.read(4 * 1024 * 1024)
        event = parse_event(payload)
        if not event.raw or (event.event and event.event != expected):
            return
        if not event.event:
            event = parse_event(payload, event=expected)
        # A local read error must still produce a valid no-op Stop reply.
        note = None
        with suppress(Exception):
            note = observe(cast(Host, host), event)
        if event.event == "stop":
            output = emit_stop_decision(bool(note), note or "", stop_dialect_for(AIToolID(host)))
            sys.stdout.write(output.stdout)
        elif note:
            output = emit_decision(
                HookDecision.context(note), output_dialect_for(AIToolID(host)), event=event.event
            )
            sys.stdout.write(output.stdout)


if __name__ == "__main__":
    main()
