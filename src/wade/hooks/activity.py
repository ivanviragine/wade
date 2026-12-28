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
        # Even a malformed payload or a failed local read needs a valid
        # no-op response when the installed command is a Stop hook.
        note = None
        with suppress(Exception):
            payload = sys.stdin.read(4 * 1024 * 1024)
            event = parse_event(payload)
            if event.raw and (not event.event or event.event == expected):
                if not event.event:
                    event = parse_event(payload, event=expected)
                if host == "codex" and event.event == "session_start":
                    with suppress(Exception):
                        from crossby import api

                        if record := getattr(api, "record_codex_start", None):
                            record(
                                event.raw.get("session_id"),
                                event.raw.get("cwd"),
                                event.raw.get("source"),
                            )
                note = observe(cast(Host, host), event)
        if expected == "stop":
            output = emit_stop_decision(bool(note), note or "", stop_dialect_for(AIToolID(host)))
            sys.stdout.write(output.stdout)
        elif note:
            output = emit_decision(
                HookDecision.context(note), output_dialect_for(AIToolID(host)), event=expected
            )
            sys.stdout.write(output.stdout)


if __name__ == "__main__":
    main()
