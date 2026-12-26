"""Git's patch text as files and hunks that a page can draw."""

from __future__ import annotations

import re

from wade.models.reading import Hunk, Patch, Patches

_LINES = 4000  # In one answer. A longer change is easier to read in an editor.
_WIDTH = 1000
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$")
_NOTES = {
    "new file mode": "New file",
    "deleted file mode": "Deleted",
    "new mode": "Its permissions changed",
    "Binary files": "Binary file",
    "GIT binary patch": "Binary file",
}


def _shown(line: str) -> str:
    line = line.removesuffix("\r") or " "  # Git can be set to leave an empty line bare.
    return line if len(line) <= _WIDTH else line[:_WIDTH] + "…"


def _file(lines: list[str], room: int) -> tuple[Patch, int]:
    """One file's part. `room` is how many of its lines still fit."""
    # Both halves of "a/NAME b/NAME" are equal unless the file moved, which has its own line.
    name = lines[0].removeprefix("diff --git ")
    path = name[len(name) // 2 + 3 :]
    was: str | None = None
    notes: list[str] = []
    hunks: list[Hunk] = []
    at, cut = 1, 0
    while at < len(lines):
        line = lines[at]
        at += 1
        if match := _HUNK.match(line):
            old, new = (int(match[i] or 1) for i in (2, 4))
            body: list[str] = []
            # The counts matter: a removed line can look like a header of its own.
            while at < len(lines) and (old > 0 or new > 0 or lines[at].startswith("\\")):
                mark = lines[at][:1]
                old -= mark in " -"
                new -= mark in " +"
                body.append(_shown(lines[at]))
                at += 1
            fits = body[: max(0, room)]
            room -= len(body)
            cut += len(body) - len(fits)
            if fits:
                hunks.append(
                    Hunk(old=int(match[1]), new=int(match[3]), title=match[5], lines=tuple(fits))
                )
        elif line.startswith("rename from "):
            was = line.removeprefix("rename from ")
        elif line.startswith("rename to "):
            path = line.removeprefix("rename to ")
        elif line.startswith(("--- a/", "+++ b/")):
            path = line[6:].rstrip("\t")
        else:
            notes += [note for start, note in _NOTES.items() if line.startswith(start)]
    patch = Patch(path=path, was=was, notes=tuple(notes), hunks=tuple(hunks), cut=cut)
    return patch, room


def parse(text: str) -> Patches:
    parts: list[list[str]] = []
    for line in text.removesuffix("\n").split("\n"):
        # No line inside a file's part starts like this. Git marks each with a character first.
        if line.startswith("diff --git "):
            parts.append([])
        if parts:
            parts[-1].append(line)
    files: list[Patch] = []
    room = _LINES
    for part in parts:
        if room <= 0:
            break
        found, room = _file(part, room)
        files.append(found)
    return Patches(files=tuple(files), more=len(parts) - len(files))
